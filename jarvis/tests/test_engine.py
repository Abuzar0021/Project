import pytest

from jarvis.actions import Action
from jarvis.engine import Engine
from jarvis.safety import is_yes, reason_to_confirm
from tests.fakes import FakeDesktop


class ScriptedBrain:
    def __init__(self, *actions):
        self.actions = actions

    def run(self, text, execute, stopped):
        for action in self.actions:
            execute(action)
        return "All done."

    def cancel(self):
        pass


def engine(desktop, brain=None, answer=False):
    asked = []
    e = Engine(desktop, brain, lambda q: asked.append(q) or answer)
    e.asked = asked
    return e


def test_fast_lane_never_calls_the_model():
    desktop = FakeDesktop()
    e = engine(desktop, ScriptedBrain(Action("mute", {"on": True})))
    assert e.handle("open notepad and type hello") == "type_text ok"
    assert [n for n, _ in desktop.did] == ["open_app", "type_text"]
    assert desktop.waited == 1, "must wait for Notepad before typing into it"


def test_a_single_open_does_not_wait():
    desktop = FakeDesktop()
    engine(desktop).handle("open notepad")
    assert desktop.waited == 0


def test_a_failed_step_stops_the_rest():
    desktop = FakeDesktop(failing=["open_app"])
    assert engine(desktop).handle("open notepad and type hello") == "open_app failed"
    assert desktop.did == []


@pytest.mark.parametrize("answer", [True, False])
def test_shutdown_waits_for_a_yes(answer):
    desktop = FakeDesktop()
    e = engine(desktop, answer=answer)
    reply = e.handle("shut down the computer")
    assert e.asked == ["Shut down the laptop?"]
    assert bool(desktop.did) is answer
    assert answer or reply == "Okay, I left it."


def test_no_ends_the_whole_job():
    desktop = FakeDesktop()
    brain = ScriptedBrain(Action("delete_file", {"path": "a"}), Action("run_command", {"command": "del a"}))
    e = engine(desktop, brain)
    assert e.handle("get rid of that thing") == "Okay, I left it."
    assert len(e.asked) == 1 and desktop.did == []


def test_stop_during_a_question_runs_nothing():
    desktop = FakeDesktop()
    e = Engine(desktop, None, lambda q: e.stop() or True)
    assert e.handle("shut down") == "Stopped."
    assert desktop.did == []


def test_stop_between_steps():
    desktop = FakeDesktop()
    e = engine(desktop)
    desktop.wait_for_window = lambda before, stopped, title: e.stop()
    assert e.handle("open notepad and type hello") == "Stopped."
    assert [n for n, _ in desktop.did] == ["open_app"]


def test_stop_before_the_work_begins_still_counts():
    desktop = FakeDesktop()
    e = engine(desktop)
    e.stop()
    assert e.handle("mute") == "Stopped." and desktop.did == []


@pytest.mark.parametrize(
    ("name", "args", "title"),
    [
        ("click", {"name": "Send"}, ""),
        ("click", {"name": "Buy now"}, ""),
        ("click", {"name": "Place your order"}, ""),
        ("click", {"name": "Yes, delete it"}, ""),
        ("press_keys", {"keys": "enter"}, "WhatsApp"),
        ("press_keys", {"keys": "ctrl+enter"}, "Anything"),
        ("press_keys", {"keys": "Delete"}, "Documents"),
        ("press_keys", {"keys": "enter"}, "Run"),
        ("type_text", {"text": "rm x\n"}, "Windows PowerShell"),
        ("open_path", {"path": "Downloads/setup.exe"}, ""),
        ("run_command", {"command": "Remove-Item x"}, ""),
        ("run_command", {"command": "Get-Process; Remove-Item x"}, ""),
        ("run_command", {"command": "Get-Process | Stop-Process"}, ""),
        ("run_command", {"command": "Get-ChildItem $(Remove-Item x)"}, ""),
        ("run_command", {"command": "Get-Date\nRemove-Item x"}, ""),
        ("run_command", {"command": "Get-Date & calc"}, ""),
        ("run_command", {"command": r"Get-ChildItem \\stranger\share"}, ""),
    ],
)
def test_asks_first(name, args, title):
    assert reason_to_confirm(Action(name, args), title, from_model=True)


@pytest.mark.parametrize(
    ("name", "args", "title", "model"),
    [
        ("click", {"name": "File"}, "", True),
        ("press_keys", {"keys": "enter"}, "Google - Chrome", True),
        ("press_keys", {"keys": "enter"}, "WhatsApp", False),
        ("run_command", {"command": "Get-Process"}, "", True),
        ("run_command", {"command": "Get-ChildItem C:\\Users -Recurse"}, "", True),
        ("open_path", {"path": "Documents/cv.pdf"}, "", True),
        ("power", {"action": "lock"}, "", True),
    ],
)
def test_does_not_nag(name, args, title, model):
    assert reason_to_confirm(Action(name, args), title, model) is None


def test_only_a_clear_yes_counts():
    assert is_yes("Yes.") and is_yes("Go ahead!") and is_yes("Yeah, do it") is False
    for heard in ["", "no", "you", "Thank you.", "yes but not that one", "yesterday", "okay stop"]:
        assert not is_yes(heard)


def test_private_text_is_not_logged(caplog):
    caplog.set_level("INFO")
    engine(FakeDesktop()).handle("type my secret diary")
    assert "secret" not in caplog.text and "type_text" in caplog.text
