"""Puts the pieces together.

Four threads: the Qt window, a worker that runs requests, a voice loop, and the
shortcut watcher. They talk through queues, events and Qt signals.
"""

from __future__ import annotations

import logging
import queue
import re
import threading
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, Signal

from .engine import Engine, Stopped
from .intents import parse
from .safety import is_no, is_yes
from .ui import Bar, Pointer, Tray

log = logging.getLogger("jarvis")

ANSWER_SECONDS = 25
MOST_WORDS = 30  # more than this from the microphone is usually other people talking
_STOP = re.compile(r"\W*(?:(?:hey\W+)?jarvis\W+)?(?:stop|cancel|never ?mind|abort)(?: (?:it|that|everything))?\W*", re.I)


class Signals(QObject):
    listening = Signal(bool)
    heard = Signal(str)
    working = Signal(str)
    question = Signal(str)
    reply = Signal(str)
    ready = Signal(str)
    level = Signal(float)
    point = Signal(int, int, str, object)


class App:
    def __init__(self, desktop: Any, brain: Any, mouth: Any, speak: bool = True) -> None:
        self.desktop, self.brain, self.mouth, self.speak = desktop, brain, mouth, speak
        self.ears: Any = None
        self.signals = Signals()
        self.engine = Engine(desktop, brain, self.ask, self.signals.working.emit)
        self._requests: queue.Queue[str] = queue.Queue()
        self._answers: queue.Queue[bool] = queue.Queue()
        self._asking = threading.Event()
        self._busy = threading.Event()
        self._wake_word = True
        # What the voice loop should do next, and the event that makes it look.
        self._mode = "wake"
        self._interrupt = threading.Event()
        self._previous_window: int | None = None

        self.bar = Bar()
        self.bar.submitted.connect(self.submit)
        self.bar.answered.connect(self.answer)
        self.bar.clicked.connect(self.call)
        self.bar.typing.connect(lambda: self._set_mode("wake"))
        self.signals.listening.connect(self.bar.show_listening)
        self.signals.heard.connect(self.bar.show_heard)
        self.signals.working.connect(self.bar.show_working)
        self.signals.question.connect(self.bar.show_question)
        self.signals.reply.connect(self.bar.show_reply)
        self.signals.level.connect(self.bar.set_level)
        self.pointer = Pointer(self._notch_bottom)
        self.signals.point.connect(self.pointer.glide)
        desktop.point_at = self.point_at

    def start(self) -> None:
        threading.Thread(target=self._work, daemon=True).start()
        threading.Thread(target=self._warm_brain, daemon=True).start()

    # Called from the window, the shortcut or the voice loop

    def call(self) -> None:
        """The shortcut was pressed: open the bar for talking or typing."""
        if self._busy.is_set():
            return
        self.mouth.hush()
        current = self.desktop.window_id()
        if not self.bar.isActiveWindow():
            self._previous_window = current
        self._set_mode("talk")
        self.bar.show_listening(True)

    def stop(self) -> None:
        self.mouth.hush()
        self._set_mode("wake")
        if self._busy.is_set():
            self.engine.stop()
            self._answers.put(False)

    def submit(self, text: str) -> None:
        if _STOP.fullmatch(text):
            self.stop()
            if not self._busy.is_set():
                self.signals.reply.emit("Okay.")
            return
        if self._asking.is_set():
            self.answer(is_yes(text))
            return
        if self._busy.is_set():
            return
        self.engine.stopped.clear()
        self._busy.set()
        self._set_mode("wake")
        self.signals.heard.emit(text)
        self._requests.put(text)

    def answer(self, yes: bool) -> None:
        if self._asking.is_set():
            self._answers.put(yes)

    def point_at(self, x: int, y: int, kind: str) -> None:
        """Called by the worker before it clicks or types: the pointer glides there first."""
        arrived = threading.Event()
        self.signals.point.emit(x, y, kind, arrived)
        arrived.wait(1)
        if self.engine.stopped.is_set():
            raise Stopped  # the user saw where it was going and said no

    def _notch_bottom(self) -> tuple[int, int]:
        """Where the pointer comes from, in physical pixels."""
        screen = self.bar.screen()
        area, ratio = screen.geometry(), screen.devicePixelRatio()
        spot = self.bar.geometry().center().x(), self.bar.geometry().bottom()
        return round(area.left() + (spot[0] - area.left()) * ratio), round(area.top() + (spot[1] - area.top()) * ratio)

    def set_wake_word(self, on: bool) -> None:
        self._wake_word = on
        self._set_mode("wake")

    def timer_done(self, label: str) -> None:
        self._respond(f"Time to {label}." if label else "Your timer is done.")

    # Worker thread

    def _work(self) -> None:
        self.desktop.start_thread()
        while True:
            text = self._requests.get()
            try:
                # Typing in the bar took the focus. Give it back before acting.
                if self._previous_window:
                    self.desktop.focus(self._previous_window)
                    self._previous_window = None
                reply = self.engine.handle(text)
            except Exception:
                log.exception("Request failed")
                reply = "Something went wrong. The details are in the log."
            finally:
                self._busy.clear()
            self._respond(reply)

    def _respond(self, reply: str) -> None:
        self.signals.reply.emit(reply)
        if self.speak:
            # File lists and command output are for reading, not listening.
            self.mouth.say(reply.splitlines()[0] if reply else "")

    def ask(self, question: str) -> bool:
        """Ask by voice and on screen. Anything but a clear yes is a no."""
        window = self.desktop.window_id()
        while not self._answers.empty():
            self._answers.get_nowait()
        self._asking.set()
        try:
            self.signals.question.emit(question)
            if self.speak:
                self.mouth.say(question)
            self._set_mode("answer")
            if self.engine.stopped.is_set():
                return False
            return self._answers.get(timeout=ANSWER_SECONDS)
        except queue.Empty:
            return False
        finally:
            self._asking.clear()
            self._set_mode("wake")
            self.mouth.hush()
            if self.desktop.window_id() != window:
                self.desktop.focus(window)

    def _warm_brain(self) -> None:
        try:
            self.brain.warm_up()
            self.signals.ready.emit("Jarvis is ready")
        except Exception as error:
            log.warning("Smart lane is off: %s", error)
            self.signals.ready.emit("Jarvis is ready for common commands. The local model is not running.")

    # Voice thread

    def start_voice(self, ears: Any) -> None:
        self.ears = ears
        ears.on_level = self.signals.level.emit
        threading.Thread(target=self._voice, daemon=True).start()

    def _set_mode(self, mode: str) -> None:
        self._mode = mode
        self._interrupt.set()

    def _voice(self) -> None:
        while True:
            try:
                self._voice_step()
            except Exception:
                log.exception("Voice stopped working")
                return

    def _voice_step(self) -> None:
        self._interrupt.clear()
        mode = self._mode
        if mode == "answer":
            self.mouth.wait()  # or it would hear its own question
            self.ears.clear()
            heard = self.ears.listen(lambda t: is_yes(t) or is_no(t), self._interrupt)
            if heard and not self._interrupt.is_set():
                self.answer(is_yes(heard))
                self._interrupt.wait(1)
        elif mode == "talk":
            self.ears.clear()
            self._hear_request(after_wake=False)
        elif not self._wake_word:
            self._interrupt.wait()
            self.ears.clear()
        elif self.ears.wait_for_wake_word(self._interrupt):
            self.mouth.hush()
            if not self._busy.is_set():
                self.signals.listening.emit(False)
            self._hear_request(after_wake=True)

    def _hear_request(self, after_wake: bool) -> None:
        text = self.ears.listen(_understood, self._interrupt, after_wake)
        if self._interrupt.is_set():
            return
        self._mode = "wake"
        unclear = not getattr(self.ears, "sure", True) or len(text.split()) > MOST_WORDS
        if text and unclear and not _understood(text):
            # A guess handed to the model makes it do something the user never asked for.
            log.info("did not catch it (%d words, %s)", len(text.split()), "unsure" if len(text.split()) <= MOST_WORDS else "too long")
            if not self._busy.is_set():
                self.signals.heard.emit(text)
                self._respond("Sorry, I didn't catch that. Say it again, or press Ctrl+Alt+J to type.")
        elif text:
            self.submit(text)
        else:
            log.info("heard nothing after %s", "the wake word" if after_wake else "the shortcut")
            if after_wake and not self._busy.is_set():
                self.signals.reply.emit("I didn't hear anything.")


def _understood(text: str) -> bool:
    return bool(_STOP.fullmatch(text)) or parse(text) is not None


def make_tray(app: App, data_folder: Path) -> Tray:
    from . import autostart

    tray = Tray(
        on_talk=app.call,
        on_wake_word=app.set_wake_word,
        on_autostart=autostart.set_enabled,
        autostart=autostart.is_enabled(),
        on_log=lambda: autostart.open_file(data_folder / "jarvis.log"),
    )
    app.signals.ready.connect(tray.setToolTip)
    tray.show()
    return tray
