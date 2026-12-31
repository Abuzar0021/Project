"""Start Jarvis.

  python -m jarvis                    the assistant, in the tray
  python -m jarvis "open notepad"     run one request and exit
  python -m jarvis --setup            download the speech models and start with Windows
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import socket
import subprocess
import sys
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from .brain import HOST, PORT, Brain
from .safety import is_yes

DATA = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Jarvis"
DEFAULTS = {"model": "lfm3", "speech_model": "base.en", "quick_speech_model": "tiny.en", "speak": True}

log = logging.getLogger("jarvis")


def settings() -> dict[str, object]:
    path = DATA / "settings.json"
    try:
        return {**DEFAULTS, **json.loads(path.read_text(encoding="utf-8"))}
    except FileNotFoundError:
        path.write_text(json.dumps(DEFAULTS, indent=2), encoding="utf-8")
    except (OSError, ValueError):
        log.warning("settings.json could not be read, so the defaults are in use")
    return dict(DEFAULTS)


def remember(**changes: object) -> None:
    path = DATA / "settings.json"
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
        path.write_text(json.dumps({**saved, **changes}, indent=2), encoding="utf-8")
    except (OSError, ValueError):
        log.warning("settings.json could not be updated")


def make_brain(chosen: dict[str, object]) -> Brain:
    return Brain(str(chosen["model"]), bool(chosen.get("cpu_only")), lambda: remember(cpu_only=True))


def make_ears(chosen: dict[str, object]) -> Any:
    from .voice import Ears

    ears = Ears(str(chosen["speech_model"]), str(chosen["quick_speech_model"] or ""))
    if chosen.get("keep_recordings"):
        ears.recordings = DATA / "recordings"
    ears.wake_from_words = bool(chosen.get("wake_from_words"))
    return ears


def start_ollama() -> None:
    """Start the local model server if it is installed but not running."""
    with socket.socket() as probe:
        probe.settimeout(0.5)
        if probe.connect_ex((HOST, PORT)) == 0:
            return
    if program := shutil.which("ollama"):
        subprocess.Popen([program, "serve"], creationflags=0x08000000, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(40):
            with socket.socket() as probe:
                probe.settimeout(0.25)
                if probe.connect_ex((HOST, PORT)) == 0:
                    return


def run_once(text: str) -> None:
    from .desktop_windows import Desktop
    from .engine import Engine

    # A console may not be able to show every character in a file name.
    sys.stdout.reconfigure(errors="replace")
    desktop = Desktop(DATA)
    desktop.start_thread()
    engine = Engine(desktop, make_brain(settings()), lambda q: is_yes(input(f"{q} ")))
    print(engine.handle(text))


def run_app() -> int:
    from PySide6.QtCore import QLockFile
    from PySide6.QtWidgets import QApplication

    from . import hotkeys
    from .app import App, make_tray
    from .desktop_windows import Desktop
    from .voice import Mouth

    # Above normal, so a busy local model cannot starve the microphone.
    import ctypes

    kernel = ctypes.windll.kernel32
    kernel.SetPriorityClass(kernel.GetCurrentProcess(), 0x8000)
    qt = QApplication(sys.argv)
    qt.setQuitOnLastWindowClosed(False)
    lock = QLockFile(str(DATA / "jarvis.lock"))
    if not lock.tryLock(100):
        return 0  # already running

    chosen = settings()
    start_brain = make_brain(chosen)
    desktop = Desktop(DATA, on_timer=lambda label: app.timer_done(label))
    app = App(desktop, start_brain, Mouth(), speak=bool(chosen["speak"]))
    tray = make_tray(app, DATA)
    app.bar.start()
    from PySide6.QtCore import QTimer

    full_screen = QTimer(interval=1000)
    full_screen.timeout.connect(lambda: app.bar.make_room(desktop.full_screen_app()))
    full_screen.start()

    # The shortcut thread must not touch the window, so it goes through Qt.
    from PySide6.QtCore import QObject, Signal

    class Keys(QObject):
        called = Signal()

    keys = Keys()
    keys.called.connect(app.call)
    hotkeys.start(
        keys.called.emit, app.stop,
        lambda: app.signals.reply.emit("Another app uses Ctrl+Alt+J. Say Hey Jarvis or click the tray icon."),
    )

    def load() -> None:
        try:
            ears = make_ears(chosen)
            ears.open()
            app.start_voice(ears)
        except Exception:
            log.exception("Voice is off")
            app.signals.reply.emit("I can't use the microphone. You can still type with Ctrl+Alt+J.")

    def start() -> None:
        start_ollama()
        app.start()

    threading.Thread(target=load, daemon=True).start()
    threading.Thread(target=start, daemon=True).start()
    code = qt.exec()
    tray.hide()
    return code


def main() -> int:
    if sys.platform != "win32":
        print("Jarvis controls Windows laptops, so it only runs on Windows.")
        return 1
    DATA.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(DATA / "jarvis.log", maxBytes=1_000_000, backupCount=1, encoding="utf-8")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", handlers=[handler])
    for noisy in ("comtypes", "httpx", "huggingface_hub", "faster_whisper"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    arguments = sys.argv[1:]
    if arguments == ["--setup"]:
        from . import autostart

        make_ears(settings())
        autostart.set_enabled(True)
        return 0
    if arguments:
        run_once(" ".join(arguments))
        return 0
    return run_app()


if __name__ == "__main__":
    sys.exit(main())
