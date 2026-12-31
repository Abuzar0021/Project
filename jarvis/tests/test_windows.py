"""Drives a real Windows desktop. Skipped everywhere else."""

import subprocess
import sys
import threading
import time

import pytest

if sys.platform != "win32":
    pytest.skip("needs Windows", allow_module_level=True)

import ctypes

ctypes.WinDLL("user32").SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))

from jarvis import autostart, win_input
from jarvis.actions import SPECS
from jarvis.brain import Brain
from jarvis.desktop_windows import Desktop
from jarvis.engine import ActionError, Engine, Stopped

# A window with a text field and a button, standing in for any app.
WINDOW = r"""
Add-Type -AssemblyName System.Windows.Forms
$f = New-Object Windows.Forms.Form -Property @{Text='Jarvis Test Window'; Width=500; Height=300; TopMost=$true}
$t = New-Object Windows.Forms.TextBox -Property @{Name='box'; Width=400; Top=20; Left=20; AccessibleName='Notes field'}
$b = New-Object Windows.Forms.Button -Property @{Text='Copy Across'; Top=80; Left=20; Width=150}
$l = New-Object Windows.Forms.Label -Property @{Text='nothing yet'; Top=140; Left=20; Width=400}
$b.Add_Click({ $l.Text = 'got ' + $t.Text })
$f.Controls.AddRange(@($t, $b, $l))
$f.Add_Shown({ $f.Activate(); $t.Focus() })
[Windows.Forms.Application]::Run($f)
"""


@pytest.fixture(scope="module")
def desktop(tmp_path_factory):
    d = Desktop(tmp_path_factory.mktemp("data"))
    d.start_thread()
    return d


@pytest.fixture
def window(desktop):
    process = subprocess.Popen(["powershell", "-NoProfile", "-Command", WINDOW], creationflags=0x08000000)
    deadline = time.monotonic() + 30
    while True:
        try:
            desktop.window("switch", "Jarvis Test Window")
            break
        except ActionError:
            assert time.monotonic() < deadline, "the test window never opened"
            time.sleep(0.2)
    time.sleep(0.5)
    yield
    process.kill()


def test_every_action_exists():
    assert [name for name in SPECS if not callable(getattr(Desktop, name, None))] == []


def test_types_clicks_and_reads(desktop, window):
    desktop.click("Notes field")
    desktop.type_text("Héllo + {world} 你好 😀")
    start = time.perf_counter()
    desktop.click("copy across")
    took = time.perf_counter() - start
    time.sleep(0.3)
    screen = desktop.read_screen()
    print(screen, f"\nclick took {took * 1000:.0f} ms")
    assert "got Héllo + {world} 你好 😀" in screen
    assert "button: Copy Across" in screen
    assert took < 1


def test_shortcuts(desktop, window):
    desktop.click("Notes field")
    desktop.type_text("wrong")
    # Select it, cut it, type, then paste it back.
    desktop.press_keys("home")
    desktop.press_keys("shift+end")
    desktop.press_keys("ctrl+x")
    desktop.type_text("right")
    desktop.press_keys("ctrl+v")
    desktop.click("Copy Across")
    time.sleep(0.3)
    assert "got rightwrong" in desktop.read_screen()


def test_missing_controls_and_windows_are_reported(desktop, window):
    with pytest.raises(ActionError, match="can't see"):
        desktop.click("Launch rocket")
    with pytest.raises(ActionError, match="can't find an open window"):
        desktop.window("close", "zzz nothing")


def test_closes_a_window(desktop, window):
    desktop.window("close", "Jarvis Test Window")
    time.sleep(1)
    with pytest.raises(ActionError):
        desktop.window("switch", "Jarvis Test Window")


def test_youtube_presses_nothing_in_another_window(desktop, window, monkeypatch):
    pressed = []
    monkeypatch.setattr("jarvis.desktop_windows.webbrowser.open", lambda url: True)
    monkeypatch.setattr("jarvis.desktop_windows.win_input.press", pressed.append)
    monkeypatch.setattr("jarvis.desktop_windows.win_input.type_text", pressed.append)
    assert not desktop._press_until_typing("/")
    threading.Timer(1, desktop.cancel).start()
    with pytest.raises(Stopped):
        desktop.youtube("lofi")
    assert pressed == []


def test_a_changing_title_is_not_the_app_that_was_opened(desktop, window):
    desktop._opening = "Notepad"
    with pytest.raises(ActionError, match="did not come to the front"):
        desktop.wait_for_window(desktop.window_id(), threading.Event(), "an older title", timeout=2)


def test_opens_an_app_and_types_into_it(desktop):
    desktop._load_apps()
    print(len(desktop._apps), "apps:", sorted(desktop._apps)[:40])
    engine = Engine(desktop, None, lambda q: False)
    reply = engine.handle("open notepad and type hello from jarvis")
    time.sleep(1)
    try:
        assert reply == "Typed."
        assert "notepad" in desktop.window_title().lower()
        found = desktop._uia.ElementFromHandle(desktop.window_id())
        assert found.CurrentName
    finally:
        subprocess.run(["taskkill", "/f", "/im", "notepad.exe"], capture_output=True)


def test_files(desktop):
    name = f"jarvis-test-{time.time_ns()}"
    desktop.create_folder(f"Documents/{name}")
    folder = desktop.folders["documents"] / name
    (folder / "a report.txt").write_text("x")
    assert str(folder / "a report.txt") in desktop.find_files("a report")
    desktop.move_file(f"Documents/{name}/a report.txt", f"Documents/{name}/b.txt")
    (folder / "c.txt").write_text("keep me")
    with pytest.raises(ActionError, match="already"):
        desktop.move_file(f"Documents/{name}/b.txt", f"Documents/{name}/c.txt")
    desktop.delete_file(f"Documents/{name}")
    assert not folder.exists()
    for path in ("Documents", "C:\\", "C:\\Windows"):
        with pytest.raises(ActionError, match="won't"):
            desktop.delete_file(path)


def test_commands(desktop):
    assert desktop.run_command("Write-Output 'zażółć'") == "zażółć"
    with pytest.raises(ActionError, match="failed"):
        desktop.run_command("exit 3")
    threading.Timer(2, desktop.cancel).start()
    start = time.monotonic()
    with pytest.raises(ActionError):
        desktop.run_command("Start-Sleep 30")
    assert time.monotonic() - start < 10


def test_facts(desktop):
    for topic in SPECS["system_info"].params["topic"].choices:
        reply = desktop.system_info(topic)
        print(reply)
        assert reply.endswith(".")


def test_volume_and_screenshot(desktop):
    try:
        print(desktop.set_volume(30), desktop.change_volume(10))
    except ActionError as error:  # test machines have no speaker
        assert "speaker" in str(error)
    try:
        desktop.set_brightness(50)
    except ActionError as error:
        assert "brightness" in str(error)
    assert "saved" in desktop.screenshot()


def test_only_web_addresses_are_opened(desktop):
    for url in ("file:///C:/Windows/system32/calc.exe", "ms-settings:display", "javascript:alert(1)"):
        with pytest.raises(ActionError):
            desktop.open_url(url)


def test_keys():
    assert win_input.parse_keys("ctrl+shift+esc") == [0x11, 0x10, 0x1B]
    assert win_input.parse_keys("ctrl++") == [0x11, 0xBB]
    assert win_input.parse_keys("Page_Down") == [0x22]
    with pytest.raises(ValueError):
        win_input.parse_keys("hyper+x")


def test_autostart():
    before = autostart.is_enabled()
    autostart.set_enabled(True)
    assert autostart.is_enabled()
    autostart.set_enabled(False)
    assert not autostart.is_enabled()
    autostart.set_enabled(before)


def test_the_windows_voice_loads():
    from jarvis.voice import _windows_voice

    print("voice:", _windows_voice())


def test_without_ollama_common_commands_still_work(desktop):
    engine = Engine(desktop, Brain("lfm3"), lambda q: False)
    assert "Ollama is not running" in engine.handle("compose a poem about rain")
    assert engine.handle("what time is it").startswith("It's")
