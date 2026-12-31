"""Keyboard and mouse input on Windows, through SendInput."""

from __future__ import annotations

import ctypes
import re
import time
from ctypes import wintypes

_user32 = ctypes.WinDLL("user32", use_last_error=True)

_MOUSE, _KEYBOARD = 0, 1
_KEY_EXTENDED, _KEY_UP, _KEY_UNICODE = 0x1, 0x2, 0x4
_MOVE, _LEFT_DOWN, _LEFT_UP, _WHEEL, _VIRTUAL_DESK, _ABSOLUTE = 0x1, 0x2, 0x4, 0x800, 0x4000, 0x8000

VK = {
    "ctrl": 0x11, "control": 0x11, "alt": 0x12, "shift": 0x10, "win": 0x5B, "windows": 0x5B, "super": 0x5B,
    "enter": 0x0D, "return": 0x0D, "esc": 0x1B, "escape": 0x1B, "tab": 0x09, "space": 0x20,
    "backspace": 0x08, "delete": 0x2E, "del": 0x2E, "insert": 0x2D, "home": 0x24, "end": 0x23,
    "pageup": 0x21, "pagedown": 0x22, "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    "printscreen": 0x2C, "=": 0xBB, "+": 0xBB, "plus": 0xBB, "-": 0xBD, "minus": 0xBD, ",": 0xBC, ".": 0xBE,
    "/": 0xBF, ";": 0xBA, "`": 0xC0, "[": 0xDB, "]": 0xDD, "\\": 0xDC, "'": 0xDE,
    "play_pause": 0xB3, "next": 0xB0, "previous": 0xB1, "stop": 0xB2,
    **{f"f{n}": 0x6F + n for n in range(1, 25)},
    **{c: ord(c.upper()) for c in "abcdefghijklmnopqrstuvwxyz0123456789"},
}
_EXTENDED = {0x5B, 0x2E, 0x2D, 0x24, 0x23, 0x21, 0x22, 0x25, 0x26, 0x27, 0x28, 0xB0, 0xB1, 0xB2, 0xB3}


class _MouseInput(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG), ("dy", wintypes.LONG), ("data", wintypes.DWORD), ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD), ("extra", ctypes.c_size_t),
    ]


class _KeyInput(ctypes.Structure):
    _fields_ = [
        ("vk", wintypes.WORD), ("scan", wintypes.WORD), ("flags", wintypes.DWORD), ("time", wintypes.DWORD),
        ("extra", ctypes.c_size_t),
    ]


class _InputUnion(ctypes.Union):
    _fields_ = [("mouse", _MouseInput), ("key", _KeyInput)]


class _Input(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("value", _InputUnion)]


def _send(inputs: list[_Input]) -> None:
    array = (_Input * len(inputs))(*inputs)
    if _user32.SendInput(len(inputs), array, ctypes.sizeof(_Input)) != len(inputs):
        # Windows blocks input to apps that run as administrator.
        raise OSError("Windows blocked the input")


def _key(vk: int, up: bool = False) -> _Input:
    flags = (_KEY_EXTENDED if vk in _EXTENDED else 0) | (_KEY_UP if up else 0)
    return _Input(_KEYBOARD, _InputUnion(key=_KeyInput(vk, _user32.MapVirtualKeyW(vk, 0), flags, 0, 0)))


def parse_keys(keys: str) -> list[int]:
    names = [k.strip().lower() for k in re.split(r"\+(?!$)", keys)]
    names = [re.sub(r"^page[ _](up|down)$", r"page\1", k) for k in names]
    if unknown := [k for k in names if k not in VK]:
        raise ValueError(f"I don't know the key {unknown[0]!r}.")
    return [VK[k] for k in names]


def press(keys: str) -> None:
    codes = parse_keys(keys)
    _send([_key(c) for c in codes] + [_key(c, up=True) for c in reversed(codes)])


def type_text(text: str) -> None:
    inputs = []
    data = text.replace("\r\n", "\n").encode("utf-16-le")
    for i in range(0, len(data), 2):
        unit = int.from_bytes(data[i : i + 2], "little")
        if unit in (0x0A, 0x0D, 0x09):
            vk = VK["tab"] if unit == 0x09 else VK["enter"]
            inputs += [_key(vk), _key(vk, up=True)]
        else:
            for flags in (_KEY_UNICODE, _KEY_UNICODE | _KEY_UP):
                inputs.append(_Input(_KEYBOARD, _InputUnion(key=_KeyInput(0, unit, flags, 0, 0))))
    for i in range(0, len(inputs), 200):
        _send(inputs[i : i + 200])


def _mouse(flags: int, data: int = 0) -> _Input:
    return _Input(_MOUSE, _InputUnion(mouse=_MouseInput(0, 0, data & 0xFFFFFFFF, flags, 0, 0)))


def _to(x: int, y: int) -> _Input:
    """A move to (x, y) in physical pixels, in the units SendInput wants."""
    left, top, width, height = (_user32.GetSystemMetrics(i) for i in (76, 77, 78, 79))
    nx = round((x - left) * 65535 / max(1, width - 1))
    ny = round((y - top) * 65535 / max(1, height - 1))
    return _Input(_MOUSE, _InputUnion(mouse=_MouseInput(nx, ny, 0, _MOVE | _ABSOLUTE | _VIRTUAL_DESK, 0, 0)))


def _and_back(at: tuple[int, int], *inputs: _Input) -> None:
    """Do it at `at`, then put the user's pointer back where it was."""
    was = wintypes.POINT()
    _user32.GetCursorPos(ctypes.byref(was))
    _send([_to(*at), *inputs])
    time.sleep(0.04)  # let the app see the pointer over it before it leaves
    _send([_to(was.x, was.y)])


def click(x: int, y: int) -> None:
    _and_back((x, y), _mouse(_LEFT_DOWN), _mouse(_LEFT_UP))


def scroll(x: int, y: int, clicks: int) -> None:
    """Positive scrolls up. The wheel moves whatever is under the pointer."""
    _and_back((x, y), _mouse(_WHEEL, 120 * clicks))


def nudge() -> None:
    """An empty input. Windows then lets this process bring a window forward."""
    _send([_mouse(0)])
