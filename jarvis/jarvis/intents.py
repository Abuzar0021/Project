"""Fast lane: turns common phrases into actions with plain rules, no AI.

parse() returns None unless it understands the whole request, so anything
unclear goes to the smart lane instead of being half done.
"""

from __future__ import annotations

import re
from collections.abc import Callable

from .actions import Action

SITES = {
    "youtube": "https://www.youtube.com",
    "google": "https://www.google.com",
    "gmail": "https://mail.google.com",
    "whatsapp web": "https://web.whatsapp.com",
    "facebook": "https://www.facebook.com",
    "instagram": "https://www.instagram.com",
    "twitter": "https://x.com",
    "reddit": "https://www.reddit.com",
    "github": "https://github.com",
    "netflix": "https://www.netflix.com",
    "amazon": "https://www.amazon.com",
    "wikipedia": "https://www.wikipedia.org",
    "chatgpt": "https://chatgpt.com",
    "linkedin": "https://www.linkedin.com",
    "google maps": "https://maps.google.com",
    "google drive": "https://drive.google.com",
}
FOLDERS = ("desktop", "documents", "downloads", "pictures", "music", "videos")

_SMALL = {
    w: i
    for i, w in enumerate(
        "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
        "fifteen sixteen seventeen eighteen nineteen".split()
    )
}
_TENS = {w: i * 10 for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
_KEY_NAMES = {
    "control": "ctrl", "windows": "win", "escape": "esc", "return": "enter", "space bar": "space",
    "spacebar": "space", "page up": "pageup", "page down": "pagedown", "back space": "backspace",
    "arrow up": "up", "arrow down": "down", "up arrow": "up", "down arrow": "down",
    "left arrow": "left", "right arrow": "right",
}
_KEY = re.compile(
    r"(ctrl|alt|shift|win|enter|esc|tab|space|backspace|delete|insert|home|end|pageup|pagedown|"
    r"up|down|left|right|f\d{1,2}|[a-z0-9])"
)
_SHORTCUTS = {
    "copy": "ctrl+c", "copy that": "ctrl+c", "copy this": "ctrl+c", "paste": "ctrl+v",
    "paste that": "ctrl+v", "paste it": "ctrl+v", "cut": "ctrl+x", "cut that": "ctrl+x",
    "undo": "ctrl+z", "undo that": "ctrl+z", "redo": "ctrl+y", "select all": "ctrl+a",
    "save": "ctrl+s", "save it": "ctrl+s", "save this": "ctrl+s", "save the file": "ctrl+s",
    "new tab": "ctrl+t", "open a new tab": "ctrl+t", "open new tab": "ctrl+t",
    "close tab": "ctrl+w", "close the tab": "ctrl+w", "close this tab": "ctrl+w",
    "reopen tab": "ctrl+shift+t", "reopen the tab": "ctrl+shift+t", "next tab": "ctrl+tab",
    "previous tab": "ctrl+shift+tab", "refresh": "f5", "refresh the page": "f5", "reload": "f5",
    "go back": "alt+left", "go forward": "alt+right", "full screen": "f11", "fullscreen": "f11",
    "zoom in": "ctrl+=", "zoom out": "ctrl+-", "switch window": "alt+tab", "switch windows": "alt+tab",
}
_NUMBER = r"(\d+|[a-z]+(?:[ -][a-z]+)?)"
# A name that carries on into another instruction is not a name.
_NOT_A_NAME = re.compile(r"\b(and|then|to|with|for|from|that|which|my|using|if|when|it|this)\b")
_FILE_WORDS = re.compile(r"\b(file|folder|document|email|message|photo|last|latest|newest|recent)\b")


def number(text: str) -> int | None:
    text = text.strip().lower().replace("-", " ")
    if text.isdecimal():
        return int(text)
    if text in ("a hundred", "one hundred", "hundred", "full", "maximum", "max"):
        return 100
    if text in ("a", "an"):
        return 1
    if text == "half":
        return 50
    words = text.split()
    if len(words) == 1:
        return _SMALL.get(text, _TENS.get(text))
    if len(words) == 2 and words[0] in _TENS and 0 < _SMALL.get(words[1], 0) < 10:
        return _TENS[words[0]] + _SMALL[words[1]]
    return None


def _clean(text: str) -> str:
    text = text.strip().strip("\"'").strip()
    text = re.sub(r"^(?:(?:hey|ok|okay|hi)[, ]+)?jarvis\b[,.!: ]*", "", text, flags=re.I)
    text = re.sub(r"^(?:(?:please|can you|could you|would you|will you|go ahead and|just)[, ]+)+", "", text, flags=re.I)
    text = re.sub(r"[, ]+(?:please|for me|thanks|thank you)(?=[.!?]*$)", "", text, flags=re.I)
    return text.strip()


def _open(name: str) -> Action | None:
    name = re.sub(r"^(?:the|my|up) ", "", name.strip())
    bare = re.sub(r" (?:app|application|website|site|folder)$", "", name)
    if bare in FOLDERS:
        return Action("open_path", {"path": bare.capitalize()})
    if bare in SITES:
        return Action("open_url", {"url": SITES[bare]})
    if re.fullmatch(r"(?:https?://)?[\w-]+(?:\.[\w-]+)*\.(?:com|org|net|io|dev|ai|co|gov|edu|tv|app|me|uk|in|pk|de|fr|ca|au)(?:/\S*)?", name):
        return Action("open_url", {"url": name if name.startswith("http") else f"https://{name}"})
    if _NOT_A_NAME.search(bare) or _FILE_WORDS.search(name) or len(bare.split()) > 4:
        return None
    return Action("open_app", {"name": bare})


def _window(action: str, name: str | None) -> Action | None:
    name = re.sub(r"^(?:the|my) |(?: window| app)$", "", (name or "").strip())
    if name in ("", "it", "this", "that", "window", "this window", "current window", "current"):
        return Action("window", {"action": action})
    if _NOT_A_NAME.search(name) or _FILE_WORDS.search(name):
        return None
    return Action("window", {"action": action, "name": name})


def _keys(text: str) -> Action | None:
    for spoken, key in _KEY_NAMES.items():
        text = re.sub(rf"\b{spoken}\b", key, text)
    parts = [p for p in re.split(r"\s*\+\s*|\s+(?:and |plus )?", re.sub(r"\bkeys?$", "", text).strip()) if p]
    if parts and all(_KEY.fullmatch(p) for p in parts):
        return Action("press_keys", {"keys": "+".join(parts)})
    return None


def _level(kind: str, value: str) -> Action | None:
    n = number(value)
    return Action(f"set_{kind}", {"level": min(n, 100)}) if n is not None else None


def _change(kind: str, sign: int, value: str | None) -> Action | None:
    n = number(value) if value else 10
    return Action(f"change_{kind}", {"delta": sign * n}) if n is not None else None


def _timer(amount: str, unit: str, label: str | None) -> Action | None:
    n = number(amount)
    if not n:
        return None
    args = {"seconds": n * {"s": 1, "m": 60, "h": 3600}[unit[0]]}
    return Action("set_timer", {**args, "label": label} if label else args)


def _youtube(query: str, action: str) -> Action | None:
    query = re.sub(r"^(?:the|a|some|my)\s+", "", query.strip(), flags=re.I)
    if not query or query.lower() in ("it", "this", "that", "youtube"):
        return None
    return Action("youtube", {"query": query, "action": action})


def _always(name: str, **args: object) -> Callable[..., Action]:
    return lambda *_: Action(name, args)


_THE = r"(?:the |my )?"
_LAPTOP = r"(?: (?:the |my )?(?:computer|laptop|pc|system|screen|windows))?"
_KIND = r"(volume|brightness)"

# Matched in order against the whole phrase, lower-cased, end punctuation removed.
_RULES: list[tuple[re.Pattern[str], Callable[..., Action | None]]] = [
    (re.compile(pattern), build)
    for pattern, build in [
        (rf"(?:set |turn |put |change )?{_THE}{_KIND}(?: up| down)?(?: to| at)? {_NUMBER}(?: ?%| percent)?", _level),
        (rf"(?:turn|set|put) (?:up|down) {_THE}{_KIND} to {_NUMBER}(?: ?%| percent)?", _level),
        (rf"(?:turn up|raise|increase) {_THE}{_KIND}(?: by {_NUMBER}(?: ?%| percent)?)?", lambda k, n: _change(k, 1, n)),
        (rf"(?:turn down|lower|reduce|decrease) {_THE}{_KIND}(?: by {_NUMBER}(?: ?%| percent)?)?", lambda k, n: _change(k, -1, n)),
        (rf"(?:turn )?{_THE}{_KIND} up", lambda k: _change(k, 1, None)),
        (rf"(?:turn )?{_THE}{_KIND} down", lambda k: _change(k, -1, None)),
        (r"louder|turn it up", _always("change_volume", delta=10)),
        (r"quieter|softer|turn it down", _always("change_volume", delta=-10)),
        (r"brighter", _always("change_brightness", delta=10)),
        (r"dimmer|dim the screen", _always("change_brightness", delta=-10)),
        (rf"(?:mute|silence)(?: {_THE}(?:sound|volume|audio|it))?{_LAPTOP}", _always("mute", on=True)),
        (rf"un ?mute(?: {_THE}(?:sound|volume|audio|it))?{_LAPTOP}", _always("mute", on=False)),
        (r"(?:play|pause|resume|unpause|play pause)(?: (?:the |this |my )?(?:music|song|video|it|media))?", _always("media", action="play_pause")),
        (r"stop (?:the )?(?:music|song|video|playback)", _always("media", action="stop")),
        (r"(?:next|skip)(?: (?:the |this )?(?:song|track|video))?", _always("media", action="next")),
        (r"(?:previous|last) (?:song|track|video)", _always("media", action="previous")),
        (rf"lock{_LAPTOP}", _always("power", action="lock")),
        (rf"(?:go to sleep|sleep{_LAPTOP}|put (?:the |my )?(?:computer|laptop|pc) to sleep)", _always("power", action="sleep")),
        (rf"(?:restart|reboot){_LAPTOP}", _always("power", action="restart")),
        (rf"(?:shut ?down|power off|turn off){_LAPTOP}", _always("power", action="shutdown")),
        (r"(?:shut|turn) (?:the |my )?(?:computer|laptop|pc) (?:down|off)", _always("power", action="shutdown")),
        (r"sign out|log out of windows", _always("power", action="sign_out")),
        (r"(?:take |grab )?(?:a )?screen ?shot(?: (?:the|my) screen)?", _always("screenshot")),
        (r"(?:show|go to) (?:the |my )?desktop|minimize (?:everything|all(?: windows)?)", _always("window", action="show_desktop")),
        (r"(?:what(?:'s| is) the time|what time is it|tell me the time|time)(?: now| right now)?", _always("system_info", topic="time")),
        (r"what(?:'s| is) (?:the date(?: today)?|today's date)|what day is it(?: today)?|what's today", _always("system_info", topic="date")),
        (r"(?:what(?:'s| is) |how(?:'s| is) )?(?:the |my )?battery(?: level| percentage| status| life)?|how much battery (?:is|do i have) left|how much battery do i have", _always("system_info", topic="battery")),
        (r"how much (?:disk |storage |free )?space (?:is|do i have) left|how much storage do i have(?: left)?", _always("system_info", topic="disk")),
        (r"(?:what(?:'s| is) on (?:the|my) screen|read (?:the|my) screen)", _always("read_screen")),
        (r"scroll (up|down)(?: a (?:bit|little))?", lambda d: Action("scroll", {"direction": d})),
        (r"scroll to the (top|bottom)", lambda d: Action("press_keys", {"keys": "ctrl+home" if d == "top" else "ctrl+end"})),
        (rf"(?:set |start )?(?:a |an )?(?:timer for )?{_NUMBER}[ -](seconds?|minutes?|hours?)(?: timer)?(?: for (.+))?", _timer),
        (rf"remind me in {_NUMBER} (seconds?|minutes?|hours?) to (.+)", _timer),
        (r"(?:snap|move) (?:this |the |this window |the window |it )?(?:to the )?(left|right)", lambda s: _window(s, None)),
        (r"(minimize|maximize|restore|close)(?: (.+))?", _window),
        (r"(?:quit|exit) (.+)", lambda n: _window("close", n)),
        (r"switch (?:back )?to (.+)", lambda n: _window("switch", n)),
        (r"(?:open|launch|start|run|go to|show me|show) (.+)", _open),
        # After the media keys above, so "play music" still presses play.
        (r"(?:play|put on) (.+)", lambda q: _youtube(q, "play")),
        (r"(?:press|hit) (?:the )?(.+)", _keys),
    ]
]

# These keep the capital letters of what was said.
_FREE_TEXT: list[tuple[re.Pattern[str], Callable[[str], Action]]] = [
    (re.compile(pattern, re.I), build)
    for pattern, build in [
        (r"(?:type|write down|dictate)(?: out)?:? (.+)", lambda t: Action("type_text", {"text": t})),
        (r"(?:open|show|go to|show me|take me to)(?: the)? (.+?)(?:'s|s'|’s)? (?:youtube )?channel(?: on youtube)?", lambda q: _youtube(q, "channel")),
        (r"(?:search|look) (?:on )?youtube for (.+)", lambda q: _youtube(q, "search")),
        (r"(?:play|watch|put on) (.+?) on youtube", lambda q: _youtube(q, "play")),
        (r"(?:search(?: for)?|find|look up|open|show(?: me)?) (.+) on youtube", lambda q: _youtube(q, "search")),
        (r"(?:directions to|navigate to|show me directions to) (.+)", lambda q: Action("web_search", {"query": q, "site": "maps"})),
        (r"(?:search(?: for)?|find|look up) (.+) on (?:google )?maps", lambda q: Action("web_search", {"query": q, "site": "maps"})),
        (r"(?:search (?:the web|google|online) for|google|look up|search for) (.+)", lambda q: Action("web_search", {"query": q})),
        (r"find (?:the |my |a )?(?:file|folder|document)s? (?:called |named )?(.+)", lambda q: Action("find_files", {"query": q})),
        (r"(?:create|make) (?:a )?(?:new )?folder (?:called |named )(.+?)(?: on (?:the|my) desktop)?", lambda n: Action("create_folder", {"path": f"Desktop/{n}"})),
        (r"(?:click|tap|select)(?: on)?(?: the)? (.+?)(?: button| link| tab)?", lambda n: Action("click", {"name": n})),
    ]
]
_SPLIT = re.compile(r"\s*(?:,\s*(?:and\s+)?(?:then\s+)?|\s+and\s+then\s+|\s+then\s+|\s+and\s+)", re.I)
_TYPING = re.compile(r"(?:type|write down|dictate)\b", re.I)


def _parse_one(text: str) -> Action | None:
    text = _clean(text)
    if not _TYPING.match(text):
        text = text.rstrip(".!? ")
    lowered = text.lower().rstrip(".!? ")
    if lowered in _SHORTCUTS:
        return Action("press_keys", {"keys": _SHORTCUTS[lowered]})
    for pattern, build in _FREE_TEXT:
        if match := pattern.fullmatch(text):
            return build(match[1].strip())
    for pattern, build in _RULES:
        if (match := pattern.fullmatch(lowered)) and (action := build(*match.groups())):
            return action
    return None


def parse(text: str) -> list[Action] | None:
    """Actions for a request, or None if any part of it is not understood."""
    text = _clean(text)
    if not text:
        return None
    # Split into steps first: "open notepad and type hi" is two. Text to type is
    # taken whole, because "type salt and pepper" is one.
    actions: list[Action] = []
    rest = text
    while rest:
        if _TYPING.match(rest):
            action, rest = _parse_one(rest), ""
        else:
            action, rest = _first_step(rest)
        if action is None:
            return None
        actions.append(action)
    return _tidy(actions)


_OPEN_YOUTUBE = Action("open_url", {"url": SITES["youtube"]})
_BROWSERS = {"chrome", "google chrome", "edge", "microsoft edge", "firefox", "browser", "the browser", "brave", "opera"}


def _tidy(actions: list[Action]) -> list[Action]:
    """Join steps a person says separately but means as one, so nothing opens twice.

    "open chrome and go to youtube and open MrBeast's channel" is one YouTube step.
    """
    done: list[Action] = []
    for action in actions:
        if action.name == "web_search" and done and done[-1] == _OPEN_YOUTUBE and "site" not in action.args:
            action = Action("youtube", {"query": action.args["query"], "action": "search"})
            done.pop()
        if action.name == "youtube":
            while done and (done[-1] == _OPEN_YOUTUBE or (done[-1].name == "open_app" and done[-1].args["name"].lower() in _BROWSERS)):
                done.pop()
        done.append(action)
    return done


def _first_step(text: str) -> tuple[Action | None, str]:
    for split in _SPLIT.finditer(text):
        action = _parse_one(text[: split.start()])
        if action and parse(text[split.end():]):
            return action, text[split.end():]
    return _parse_one(text), ""
