import time

import pytest

from jarvis.actions import SPECS, Action, validate
from jarvis.intents import parse


def one(action, /, **args):
    return [Action(action, args)]


@pytest.mark.parametrize(
    ("said", "expected"),
    [
        ("Open Notepad.", one("open_app", name="notepad")),
        ("Hey Jarvis, can you open Google Chrome please?", one("open_app", name="google chrome")),
        ("open youtube", one("open_url", url="https://www.youtube.com")),
        ("Go to bbc.co.uk", one("open_url", url="https://bbc.co.uk")),
        ("open my downloads folder", one("open_path", path="Downloads")),
        ("Set the volume to 30%.", one("set_volume", level=30)),
        ("volume twenty five", one("set_volume", level=25)),
        ("turn the volume up to 80", one("set_volume", level=80)),
        ("turn up the volume", one("change_volume", delta=10)),
        ("turn the volume down", one("change_volume", delta=-10)),
        ("lower the brightness by 20", one("change_brightness", delta=-20)),
        ("mute", one("mute", on=True)),
        ("Unmute.", one("mute", on=False)),
        ("pause the music", one("media", action="play_pause")),
        ("next song", one("media", action="next")),
        ("Play lofi beats on YouTube", one("youtube", query="lofi beats", action="play")),
        ("play some lofi beats", one("youtube", query="lofi beats", action="play")),
        ("open MrBeast's channel", one("youtube", query="MrBeast", action="channel")),
        ("open the MrBeast channel on youtube", one("youtube", query="MrBeast", action="channel")),
        ("search youtube for cooking videos", one("youtube", query="cooking videos", action="search")),
        ("open chrome and go to youtube and open MrBeast's channel", one("youtube", query="MrBeast", action="channel")),
        ("open youtube and search for cat videos", one("youtube", query="cat videos", action="search")),
        ("play music", one("media", action="play_pause")),
        ("search for best pizza in Lahore", one("web_search", query="best pizza in Lahore")),
        ("Type Hello World.", one("type_text", text="Hello World.")),
        ("type salt and pepper, then mix", one("type_text", text="salt and pepper, then mix")),
        ("press control shift escape", one("press_keys", keys="ctrl+shift+esc")),
        ("press enter", one("press_keys", keys="enter")),
        ("copy that", one("press_keys", keys="ctrl+c")),
        ("close this window", one("window", action="close")),
        ("close Spotify", one("window", action="close", name="spotify")),
        ("switch to chrome", one("window", action="switch", name="chrome")),
        ("minimize everything", one("window", action="show_desktop")),
        ("click on the Sign In button", one("click", name="Sign In")),
        ("take a screenshot", one("screenshot")),
        ("what time is it?", one("system_info", topic="time")),
        ("set a timer for ten minutes", one("set_timer", seconds=600)),
        ("remind me in 5 minutes to call mum", one("set_timer", seconds=300, label="call mum")),
        ("lock my laptop", one("power", action="lock")),
        ("shut down the computer", one("power", action="shutdown")),
        ("make a folder called Trip Photos on my desktop", one("create_folder", path="Desktop/Trip Photos")),
        (
            "Open Notepad and type hello",
            [Action("open_app", {"name": "notepad"}), Action("type_text", {"text": "hello"})],
        ),
        (
            "open chrome, then set volume to 20 and minimize spotify",
            [
                Action("open_app", {"name": "chrome"}),
                Action("set_volume", {"level": 20}),
                Action("window", {"action": "minimize", "name": "spotify"}),
            ],
        ),
        ("search for salt and pepper", one("web_search", query="salt and pepper")),
    ],
)
def test_understands(said, expected):
    assert parse(said) == expected
    for action in expected:
        assert validate(action.name, action.args) == action


@pytest.mark.parametrize(
    "said",
    [
        "",
        "Jarvis",
        "open the last invoice from Sam",
        "open chrome and book me a flight",
        "find last month's invoice and email it to Sam",
        "tell me a joke",
        "close the document I was editing",
        "set the volume to purple",
        "run that thing for my homework",
        "delete my downloads",
        "press the big red button",
    ],
)
def test_leaves_the_rest_to_the_smart_lane(said):
    assert parse(said) is None


def test_is_instant():
    start = time.perf_counter()
    for _ in range(100):
        parse("open chrome, then set the volume to 20 and book me a flight to Lahore and email Sam")
    assert (time.perf_counter() - start) / 100 < 0.005


def test_validate_rejects_what_a_model_may_invent():
    for name, args in [
        ("format_disk", {}),
        ("set_volume", {}),
        ("set_volume", {"level": "loud"}),
        ("open_app", {"name": "x", "admin": True}),
        ("power", {"action": "explode"}),
        ("open_app", ["x"]),
        ("type_text", {"text": ""}),
    ]:
        with pytest.raises(ValueError):
            validate(name, args)
    assert validate("set_volume", {"level": "30.0"}).args == {"level": 30}
    assert "read_screen" in SPECS
