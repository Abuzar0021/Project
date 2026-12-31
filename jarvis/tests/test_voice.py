import numpy as np
import pytest

from jarvis.hotkeys import DoublePress
from jarvis.intents import parse
from jarvis.voice import _WAKE_IN_TEXT, CHUNK, CHUNK_SECONDS, listen

LOUD, QUIET = np.ones(CHUNK, np.int16), np.zeros(CHUNK, np.int16)


def hear(pattern, texts, start=None, accurate=None):
    """pattern: "#" is speech and "." is silence, 80 ms each. Returns text and seconds used."""
    chunks = iter([LOUD if c == "#" else QUIET for c in pattern])
    used = [0]

    def read():
        used[0] += 1
        return next(chunks, None)

    texts = iter(texts)
    text = listen(read, lambda c: bool(c.any()), lambda _: next(texts), lambda t: parse(t) is not None, start, accurate)
    return text, used[0] * CHUNK_SECONDS


def test_a_known_command_skips_the_accurate_model():
    heard = []
    text, _ = hear("#####" + "." * 40, ["Mute."], accurate=lambda _: heard.append(1) or "x")
    assert text == "Mute." and heard == []


def test_anything_else_is_heard_again_by_the_accurate_model():
    text, _ = hear("#####" + "." * 40, ["its to dark hear"], accurate=lambda _: "It's too dark in here.")
    assert text == "It's too dark in here."


def test_a_known_command_runs_at_the_first_short_pause():
    text, seconds = hear("#####" + "." * 40, ["Open Notepad."])
    assert text == "Open Notepad."
    assert seconds - 5 * CHUNK_SECONDS < 0.45


def test_an_unclear_request_waits_until_you_finish():
    text, _ = hear("#####.....#####" + "." * 40, ["find the invoice", "find the invoice and email it"])
    assert text == "find the invoice and email it"


def test_silence_returns_nothing():
    assert hear("." * 200, [])[0] == ""


def test_pausing_after_the_wake_word_is_fine():
    text, _ = hear("." * 15 + "#####" + "." * 40, ["Hey Jarvis.", "mute"], start=[LOUD] * 5)
    assert text == "mute"


def test_noise_that_is_not_words_is_ignored():
    assert hear("##" + "." * 200, [""])[0] == ""


@pytest.mark.parametrize(
    ("heard", "wakes"),
    [("Hey Jarvis, open Notepad.", True), ("Jarvis mute", True), ("Hey, Jervis.", True), ("Ok Jarvis", True),
     ("I told Jarvis already", False), ("Hey Travis", False), ("open Notepad", False)],
)
def test_the_wake_word_is_also_found_in_words(heard, wakes):
    assert bool(_WAKE_IN_TEXT.match(heard)) is wakes


def test_esc_must_be_pressed_twice_quickly():
    keys = DoublePress()
    assert not keys.update(True, 0)
    assert not keys.update(True, 0.1), "holding it is one press"
    keys.update(False, 0.2)
    assert keys.update(True, 0.3)
    keys.update(False, 0.4)
    assert not keys.update(True, 0.5), "a third press starts again"
    keys.update(False, 0.6)
    assert not keys.update(True, 5)
