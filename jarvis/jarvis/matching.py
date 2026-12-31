"""Matching spoken names to real ones, and working out file paths."""

from __future__ import annotations

import re
from collections.abc import Iterable
from difflib import SequenceMatcher
from pathlib import Path, PurePath

from .engine import ActionError

ALIASES = {
    "vs code": "visual studio code", "code": "visual studio code", "edge": "microsoft edge",
    "browser": "microsoft edge", "explorer": "file explorer", "files": "file explorer", "cmd": "command prompt",
    "terminal": "terminal", "calc": "calculator", "ppt": "powerpoint", "control panel": "control panel",
}


def _plain(text: str) -> str:
    return " ".join(re.sub(r"[^\w]+", " ", text.lower()).split())


def score(wanted: str, candidate: str) -> float:
    """How well a spoken name fits a real one, from 0 to 1."""
    wanted, candidate = _plain(wanted), _plain(candidate)
    if not wanted or not candidate:
        return 0
    if wanted == candidate:
        return 1
    if wanted.replace(" ", "") == candidate.replace(" ", ""):
        return 0.98
    # A whole-word match, better the more of the name it covers.
    if re.search(rf"\b{re.escape(wanted)}\b", candidate):
        return 0.8 + 0.15 * len(wanted) / len(candidate)
    if len(wanted) >= 4 and candidate.startswith(wanted):
        return 0.8
    ratio = SequenceMatcher(None, wanted, candidate).ratio()
    return ratio if ratio >= 0.8 else 0


def best_match(wanted: str, names: Iterable[str]) -> str | None:
    wanted = ALIASES.get(_plain(wanted), wanted)
    best, best_score = None, 0.0
    for name in names:
        s = score(wanted, name)
        # "Uninstall Foo" and "Foo Help" are never what "open Foo" means.
        if re.search(r"\b(uninstall|help|readme|website|documentation)\b", name, re.I) and s < 1:
            s *= 0.5
        if s > best_score:
            best, best_score = name, s
    return best if best_score >= 0.7 else None


# "YouTube - Google Chrome", "(3) Lofi - YouTube - Google Chrome", "YouTube and 2 more pages - ... Edge"
_YOUTUBE_TITLE = re.compile(r"(?:^|[-–—] |\) )YouTube(?: and \d+ more pages?)?(?= [-–—] |$)")


def is_youtube_title(title: str) -> bool:
    """True for a YouTube page, not for a document or search that only mentions it."""
    return bool(_YOUTUBE_TITLE.search(title))


def resolve_path(text: str, folders: dict[str, Path]) -> Path:
    """Turn "Desktop/notes.txt" or a full path into a real path."""
    parts = [p for p in re.split(r"[\\/]+", text.strip().strip("\"'")) if p]
    if parts and (folder := folders.get(parts[0].lower())):
        if ".." in parts:
            raise ActionError("I can't use '..' in a path.")
        return folder.joinpath(*parts[1:])
    path = Path(text.strip().strip("\"'"))
    if not path.is_absolute() or ".." in path.parts:
        raise ActionError(f"I need the full location of {text}.")
    return path


def is_protected(path: PurePath, protected: Iterable[PurePath]) -> bool:
    """True for a drive, a folder in `protected`, or anything that contains one."""
    return path.parent == path or any(path == p or path in p.parents for p in protected)
