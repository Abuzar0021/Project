import os
import threading
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from jarvis.engine import Stopped
from jarvis.app import App
from tests.fakes import FakeDesktop


class QuietMouth:
    def __init__(self):
        self.said = []

    def say(self, text):
        self.said.append(text)

    def hush(self): ...
    def wait(self): ...


class NoBrain:
    def warm_up(self): ...
    def cancel(self): ...
    def run(self, text, execute, stopped):
        stopped.wait(5)
        return "too late"


class FakeEars:
    """Hears a list of phrases, one per listen."""

    def __init__(self, *phrases):
        self.phrases = list(phrases)

    def clear(self): ...

    def wait_for_wake_word(self, interrupt):
        interrupt.wait(0.05)
        return bool(self.phrases) and not interrupt.is_set()

    def listen(self, understood, stop, after_wake=False):
        if self.phrases:
            return self.phrases.pop(0)
        stop.wait(5)
        return ""


@pytest.fixture
def app():
    qt = QApplication.instance() or QApplication([])
    desktop = FakeDesktop()
    desktop.start_thread = lambda: None
    desktop.focused = []
    desktop.focus = desktop.focused.append
    app = App(desktop, NoBrain(), QuietMouth())
    app.start()

    def until(check, timeout=3):
        end = time.monotonic() + timeout
        while not check():
            assert time.monotonic() < end, "timed out"
            qt.processEvents()
            time.sleep(0.005)

    app.until = until
    yield app
    app.stop()
    app.bar.hide()


def test_a_typed_command_runs_and_gives_focus_back(app):
    app.desktop.window_id = lambda: 42
    app.call()
    app.bar.entry.setText("open notepad")
    app.bar.entry.returnPressed.emit()
    app.until(lambda: app.bar.message.text() == "open_app ok")
    assert app.desktop.focused[0] == 42
    assert app.desktop.did == [("open_app", {"name": "notepad"})]


def test_a_spoken_command_runs(app):
    app.start_voice(FakeEars("Hey Jarvis, mute"))
    app.until(lambda: app.desktop.did == [("mute", {"on": True})])


@pytest.mark.parametrize(("answer", "runs"), [("yes", True), ("no", False), ("hmm what", False)])
def test_a_spoken_answer_decides(app, answer, runs):
    app.start_voice(FakeEars("shut down", answer))
    app.until(lambda: app.mouth.said and app.mouth.said[-1] in ("power ok", "Okay, I left it."))
    assert bool(app.desktop.did) is runs


def test_the_buttons_answer_too(app):
    app.submit("restart")
    app.until(lambda: app.bar.yes.isVisible())
    assert app.bar.message.text() == "Restart the laptop?"
    app.bar.yes.click()
    app.until(lambda: app.desktop.did == [("power", {"action": "restart"})])


def test_stop_ends_a_question_and_a_long_job(app):
    for request in ("shut down", "something only the smart lane can do"):
        app.submit(request)
        app.until(app._busy.is_set)
        threading.Timer(0.1, app.stop).start()
        app.until(lambda: app.bar.message.text() == "Stopped.", 2)
        app.until(lambda: not app._busy.is_set())
        app.bar.message.clear()
    assert app.desktop.did == []


def test_a_doubtful_guess_is_not_acted_on(app):
    ears = FakeEars("the monitor of plate")
    ears.sure = False
    app.start_voice(ears)
    app.until(lambda: app.mouth.said and "didn't catch" in app.mouth.said[-1])
    assert app.desktop.did == []


def test_a_doubtful_known_command_still_runs(app):
    ears = FakeEars("mute")
    ears.sure = False
    app.start_voice(ears)
    app.until(lambda: app.desktop.did == [("mute", {"on": True})])


def test_clicking_the_notch_opens_it_for_typing(app):
    app.bar.clicked.emit()
    assert app.bar.entry.isVisible() and app.bar.message.text() == "Listening"


def test_the_pointer_goes_there_before_jarvis_acts(app):
    seen = []
    app.signals.point.connect(lambda x, y, kind, arrived: (seen.append((x, y, kind)), arrived.set()))
    app.desktop.point_at(120, 340, "click")
    assert seen == [(120, 340, "click")]


def test_the_bar_does_not_take_focus_unless_it_is_for_typing(app):
    from PySide6.QtCore import Qt

    app.bar.show_working("x")
    assert app.bar.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    app.bar.show_listening(True)
    assert not app.bar.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)


def test_stop_while_the_pointer_is_moving_cancels_the_click(app):
    app._busy.set()
    app.signals.point.disconnect()
    app.signals.point.connect(lambda x, y, kind, arrived: (app.stop(), arrived.set()))
    with pytest.raises(Stopped):
        app.point_at(5, 5, "click")
