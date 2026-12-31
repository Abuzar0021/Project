"""Starting with Windows, through the current user's Run key."""

from __future__ import annotations

import os
import sys
import winreg
from pathlib import Path

_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_NAME = "Jarvis"


def is_enabled() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _KEY) as key:
            winreg.QueryValueEx(key, _NAME)
        return True
    except OSError:
        return False


def set_enabled(on: bool) -> None:
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _KEY) as key:
        if on:
            program = Path(sys.executable).with_name("pythonw.exe")
            winreg.SetValueEx(key, _NAME, 0, winreg.REG_SZ, f'"{program}" -m jarvis')
        elif is_enabled():
            winreg.DeleteValue(key, _NAME)


def open_file(path: Path) -> None:
    os.startfile(path)
