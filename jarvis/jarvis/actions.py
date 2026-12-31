"""Every action Jarvis can take. Both lanes produce these and nothing else."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Action:
    name: str
    args: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Param:
    type: type
    description: str
    required: bool = True
    choices: tuple[str, ...] = ()


@dataclass(frozen=True)
class Spec:
    description: str
    params: dict[str, Param] = field(default_factory=dict)


FOLDER_HINT = "Full path, or one starting with Desktop, Documents, Downloads, Pictures, Music or Videos"

SPECS: dict[str, Spec] = {
    "open_app": Spec("Open an installed app by name.", {"name": Param(str, "App name, such as Notepad")}),
    "open_url": Spec("Open a website in the browser.", {"url": Param(str, "Web address")}),
    "youtube": Spec(
        "Do anything on YouTube in one step: search it, play the best matching video, or open a channel. "
        "Opens YouTube and types the search where the user can watch.",
        {
            "query": Param(str, "What to search for, or the channel's name"),
            "action": Param(str, "What to do, default search", False, ("search", "play", "channel")),
        },
    ),
    "web_search": Spec(
        "Search the web in the browser.",
        {
            "query": Param(str, "What to search for"),
            "site": Param(str, "Where to search", False, ("google", "youtube", "maps", "wikipedia", "amazon")),
        },
    ),
    "window": Spec(
        "Control a window. Without a name it is the current window.",
        {
            "action": Param(
                str, "What to do", True,
                ("switch", "minimize", "maximize", "restore", "close", "left", "right", "show_desktop"),
            ),
            "name": Param(str, "App or window title", False),
        },
    ),
    "set_volume": Spec("Set the volume.", {"level": Param(int, "0 to 100")}),
    "change_volume": Spec("Raise or lower the volume.", {"delta": Param(int, "Points, negative for quieter")}),
    "mute": Spec("Mute or unmute sound.", {"on": Param(bool, "true to mute, false to unmute")}),
    "set_brightness": Spec("Set the screen brightness.", {"level": Param(int, "0 to 100")}),
    "change_brightness": Spec("Change the brightness.", {"delta": Param(int, "Points, negative for dimmer")}),
    "media": Spec(
        "Control music or video.",
        {"action": Param(str, "Media key", True, ("play_pause", "next", "previous", "stop"))},
    ),
    "type_text": Spec("Type text where the cursor is.", {"text": Param(str, "Text to type")}),
    "press_keys": Spec("Press a key or shortcut.", {"keys": Param(str, "Such as enter, ctrl+s or alt+tab")}),
    "click": Spec(
        "Click a button, link, tab or field in the current window by its visible name.",
        {"name": Param(str, "Visible name")},
    ),
    "scroll": Spec(
        "Scroll the current window.",
        {
            "direction": Param(str, "Direction", True, ("up", "down")),
            "amount": Param(int, "Wheel clicks, default 5", False),
        },
    ),
    "read_screen": Spec("List the names of the text, buttons and fields in the current window."),
    "screenshot": Spec("Save a screenshot to Pictures."),
    "find_files": Spec("Find files or folders by name.", {"query": Param(str, "Part of the name")}),
    "open_path": Spec("Open a file or folder.", {"path": Param(str, FOLDER_HINT)}),
    "create_folder": Spec("Create a folder.", {"path": Param(str, FOLDER_HINT)}),
    "move_file": Spec(
        "Move or rename a file or folder.",
        {"source": Param(str, FOLDER_HINT), "destination": Param(str, FOLDER_HINT)},
    ),
    "delete_file": Spec("Move a file or folder to the Recycle Bin.", {"path": Param(str, FOLDER_HINT)}),
    "compose_email": Spec(
        "Open a draft email for the user to check. Does not send it.",
        {
            "to": Param(str, "Email address, if known", False),
            "subject": Param(str, "Subject", False),
            "body": Param(str, "Message", False),
        },
    ),
    "system_info": Spec(
        "Read a fact about the laptop.",
        {"topic": Param(str, "Which fact", True, ("time", "date", "battery", "memory", "disk"))},
    ),
    "set_timer": Spec(
        "Start a timer.",
        {"seconds": Param(int, "Length in seconds"), "label": Param(str, "What it is for", False)},
    ),
    "power": Spec(
        "Lock, sleep, restart or shut down the laptop, or sign out.",
        {"action": Param(str, "What to do", True, ("lock", "sleep", "restart", "shutdown", "sign_out"))},
    ),
    "run_command": Spec(
        "Run a PowerShell command and read its output. Use only when no other tool fits.",
        {"command": Param(str, "PowerShell command")},
    ),
}

_JSON_TYPES = {str: "string", int: "integer", bool: "boolean"}


def tool_schemas() -> list[dict[str, Any]]:
    """The action table in the form local models expect."""
    tools = []
    for name, spec in SPECS.items():
        properties = {}
        for key, param in spec.params.items():
            prop: dict[str, Any] = {"type": _JSON_TYPES[param.type], "description": param.description}
            if param.choices:
                prop["enum"] = list(param.choices)
            properties[key] = prop
        tools.append(
            {
                "type": "function",
                "function": {
                    "name": name,
                    "description": spec.description,
                    "parameters": {
                        "type": "object",
                        "properties": properties,
                        "required": [k for k, p in spec.params.items() if p.required],
                    },
                },
            }
        )
    return tools


def validate(name: str, args: Any) -> Action:
    """Check an action a model asked for. Raises ValueError saying what is wrong."""
    spec = SPECS.get(name)
    if spec is None:
        raise ValueError(f"There is no action called {name!r}.")
    if not isinstance(args, dict):
        raise ValueError(f"{name} needs named arguments.")
    unknown = sorted(set(args) - set(spec.params))
    if unknown:
        raise ValueError(f"{name} does not take {', '.join(unknown)}.")
    clean: dict[str, Any] = {}
    for key, param in spec.params.items():
        value = args.get(key)
        if value is None or value == "":
            if param.required:
                raise ValueError(f"{name} needs {key}.")
            continue
        clean[key] = _convert(name, key, param, value)
    return Action(name, clean)


def _convert(name: str, key: str, param: Param, value: Any) -> Any:
    if param.type is int:
        # Small models often send numbers as text or as 30.0.
        try:
            return round(float(value))
        except (TypeError, ValueError, OverflowError):
            raise ValueError(f"{name}: {key} must be a number.") from None
    if param.type is bool:
        if isinstance(value, bool):
            return value
        if str(value).lower() in ("true", "false"):
            return str(value).lower() == "true"
        raise ValueError(f"{name}: {key} must be true or false.")
    if not isinstance(value, str):
        raise ValueError(f"{name}: {key} must be text.")
    if param.choices and value not in param.choices:
        raise ValueError(f"{name}: {key} must be one of {', '.join(param.choices)}.")
    return value
