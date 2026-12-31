"""Decides which actions need a yes from the user first."""

from __future__ import annotations

import re

from .actions import Action

# Button names that send, buy, delete, install or agree to something.
_RISKY_BUTTON = re.compile(
    r"\b(send|submit|post|publish|tweet|reply all|share|pay|buy|purchase|order|checkout|check out|subscribe|"
    r"donate|transfer|withdraw|book|delete|remove|erase|discard|format|reset|empty|uninstall|install|run|"
    r"allow|accept|agree|authorize|approve|confirm|unsubscribe|cancel (?:order|subscription|plan)|"
    r"don't save|sign out|log out|deactivate|close account|yes)\b",
    re.I,
)
# Windows where Enter can send a message, pay, or run a command.
_ENTER_MATTERS = re.compile(
    r"mail|outlook|message|whatsapp|telegram|discord|slack|teams|messenger|signal|skype|chat|instagram|facebook|"
    r"checkout|payment|cart|bank|paypal|powershell|command prompt|terminal|cmd|console|bash|ubuntu|^run$",
    re.I,
)
_PROGRAM = re.compile(r"\.(exe|msi|msix|appx|bat|cmd|com|ps1|vbs|vbe|js|jse|wsf|hta|scr|reg|lnk|url|jar|py|pyw)\s*$", re.I)
# One known read-only command, with nothing that could chain or nest another.
_READ_ONLY = re.compile(
    r"[ \t]*(get-process|get-date|get-service|get-computerinfo|get-volume|get-netipaddress|get-uptime|"
    r"get-childitem|get-psdrive|get-netadapter|hostname|whoami|ipconfig|systeminfo|tasklist)"
    r"(?:[ \t](?!.*\\\\)[\w:\\/.*?\"' ,-]*)?",
    re.I,
)
_POWER = {
    "restart": "Restart the laptop?",
    "shutdown": "Shut down the laptop?",
    "sign_out": "Sign out of Windows?",
}


def reason_to_confirm(action: Action, window_title: str = "", from_model: bool = False) -> str | None:
    """The question to ask before doing this, or None to go ahead.

    from_model marks actions the local model chose. Those are checked harder:
    a user who says "press enter" meant it, but a model can be wrong or can be
    misled by text on the screen.
    """
    args = action.args
    match action.name:
        case "delete_file":
            return f"Move {args['path']} to the Recycle Bin?"
        case "power":
            return _POWER.get(args["action"])
        case "run_command":
            if _READ_ONLY.fullmatch(args["command"]):
                return None
            return f"Run this command? {args['command']}"
        case "open_path" if _PROGRAM.search(args["path"]):
            return f"Run {args['path']}?"
        case "click" if _RISKY_BUTTON.search(args["name"]):
            return f"Click {args['name']}?"
        case "press_keys" if from_model and _keys_matter(args["keys"], window_title):
            return f"Press {args['keys']} in {window_title or 'the current window'}?"
        case "type_text" if from_model and re.search(r"[\r\n]", args["text"]) and _ENTER_MATTERS.search(window_title):
            return f"Type and enter this in {window_title}? {args['text']}"
    return None


def _keys_matter(keys: str, window_title: str) -> bool:
    parts = {p.strip().lower() for p in keys.split("+")}
    if "delete" in parts or "del" in parts:
        return True
    if parts & {"enter", "return", "space"}:
        return bool(parts & {"ctrl", "alt"}) or bool(_ENTER_MATTERS.search(window_title))
    return False


_YES = {
    "yes", "yeah", "yep", "yup", "sure", "ok", "okay", "do it", "go ahead", "confirm", "yes please", "yes do it",
    "yes go ahead", "please do", "correct",
}


def is_yes(heard: str) -> bool:
    """Only a clear yes counts. Silence, noise and anything longer are a no."""
    words = re.sub(r"[^a-z ]", "", heard.lower())
    words = re.sub(r"\bjarvis\b", "", words)
    return " ".join(words.split()) in _YES


def is_no(heard: str) -> bool:
    return bool(re.match(r"\W*(no|nope|nah|don't|do not|stop|cancel|never ?mind|leave it)\b", heard, re.I))
