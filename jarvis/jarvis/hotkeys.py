"""The global shortcut (Ctrl+Alt+J) and Esc twice, which stops everything."""

from __future__ import annotations

import ctypes
import threading
import time
from collections.abc import Callable
from ctypes import wintypes

DOUBLE_PRESS = 0.6
_WM_HOTKEY = 0x0312


class DoublePress:
    """Spots two separate presses close together."""

    def __init__(self) -> None:
        self._was_down = False
        self._last = float("-inf")

    def update(self, down: bool, now: float) -> bool:
        pressed = down and not self._was_down
        self._was_down = down
        if not pressed:
            return False
        double = now - self._last <= DOUBLE_PRESS
        self._last = float("-inf") if double else now
        return double


def start(on_call: Callable[[], None], on_stop: Callable[[], None], on_taken: Callable[[], None]) -> None:
    threading.Thread(target=_watch, args=(on_call, on_stop, on_taken), daemon=True).start()


def _watch(on_call: Callable[[], None], on_stop: Callable[[], None], on_taken: Callable[[], None]) -> None:
    user32 = ctypes.WinDLL("user32")
    # Ctrl + Alt, without repeats while held.
    if not user32.RegisterHotKey(None, 1, 0x1 | 0x2 | 0x4000, ord("J")):
        on_taken()
    message, escape = wintypes.MSG(), DoublePress()
    while True:
        while user32.PeekMessageW(ctypes.byref(message), None, 0, 0, 1):
            if message.message == _WM_HOTKEY:
                on_call()
        # Only Esc is checked. No other key is looked at or recorded.
        if escape.update(bool(user32.GetAsyncKeyState(0x1B) & 0x8000), time.monotonic()):
            on_stop()
        time.sleep(0.02)
