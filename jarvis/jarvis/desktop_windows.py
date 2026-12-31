"""Carries out each action on a real Windows desktop.

Every method named after an action returns a short sentence for the user, or
raises ActionError. All calls must come from one thread, which calls
start_thread() first.
"""

from __future__ import annotations

import ctypes
import json
import os
import shutil
import subprocess
import threading
import time
import webbrowser
from collections.abc import Callable
from ctypes import wintypes
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote, quote_plus, urlsplit

import comtypes
import comtypes.client
from PIL import ImageGrab

from . import win_input
from .engine import ActionError, Stopped
from .matching import best_match, is_protected, is_youtube_title, resolve_path, score

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_shell32 = ctypes.WinDLL("shell32")
_dwmapi = ctypes.WinDLL("dwmapi")
_EnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
_user32.GetForegroundWindow.restype = wintypes.HWND
_user32.EnumWindows.argtypes = [_EnumProc, wintypes.LPARAM]
for _function in ("GetWindowTextW", "ShowWindow", "SetForegroundWindow", "IsIconic", "IsWindowVisible", "PostMessageW",
                  "GetWindowRect", "GetWindowThreadProcessId"):
    _arguments = {
        "GetWindowTextW": [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int],
        "ShowWindow": [wintypes.HWND, ctypes.c_int],
        "PostMessageW": [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM],
        "GetWindowRect": [wintypes.HWND, ctypes.POINTER(wintypes.RECT)],
        "GetWindowThreadProcessId": [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)],
    }
    getattr(_user32, _function).argtypes = _arguments.get(_function, [wintypes.HWND])
_dwmapi.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
_user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
_user32.MonitorFromWindow.restype = wintypes.HANDLE
_user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
_user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
_kernel32.OpenProcess.restype = wintypes.HANDLE
_kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_kernel32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD),
]

NO_WINDOW = 0x08000000
SEARCH = {
    "google": "https://www.google.com/search?q=",
    "youtube": "https://www.youtube.com/results?search_query=",
    "maps": "https://www.google.com/maps/search/",
    "wikipedia": "https://en.wikipedia.org/w/index.php?search=",
    "amazon": "https://www.amazon.com/s?k=",
}
_KNOWN_FOLDERS = {
    "desktop": "{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}",
    "documents": "{FDD39AD0-238F-46AF-ADB4-6C85480369C7}",
    "downloads": "{374DE290-123F-4565-9164-39C4925E467B}",
    "pictures": "{33E28130-4E1E-4676-835A-98395C3BC3BB}",
    "music": "{4BD8D571-6D19-48D3-BE97-422220080E43}",
    "videos": "{18989B1D-99B5-455B-841C-AB7C74E4DDFC}",
}
_CONTROL_NAMES = {
    50000: "button", 50002: "checkbox", 50003: "dropdown", 50004: "field", 50005: "link", 50007: "item",
    50011: "menu item", 50013: "radio button", 50019: "tab", 50020: "text", 50024: "tree item", 50029: "row",
    50030: "document", 50031: "button",
}
_CLICKABLE = set(_CONTROL_NAMES) - {50020, 50030}
# A whole page, pane or window shares the title's words but clicking it does nothing.
_CONTAINERS = {50030, 50032, 50033}
_BROWSER_CLASSES = {"Chrome_WidgetWin_1", "MozillaWindowClass"}  # Chrome, Edge, Brave, Opera; Firefox


def powershell(command: str) -> list[str]:
    utf8 = "[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
    return ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", utf8 + command]


class _FileOperation(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND), ("func", wintypes.UINT), ("source", ctypes.c_void_p), ("target", ctypes.c_void_p),
        ("flags", ctypes.c_uint16), ("aborted", wintypes.BOOL), ("mappings", ctypes.c_void_p),
        ("title", wintypes.LPCWSTR),
    ]


class _PowerStatus(ctypes.Structure):
    _fields_ = [
        ("plugged_in", ctypes.c_byte), ("flag", ctypes.c_ubyte), ("percent", ctypes.c_ubyte),
        ("saver", ctypes.c_byte), ("seconds_left", wintypes.DWORD), ("full_seconds", wintypes.DWORD),
    ]


class _MonitorInfo(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("monitor", wintypes.RECT), ("work", wintypes.RECT), ("flags", wintypes.DWORD)]


class _MemoryStatus(ctypes.Structure):
    _fields_ = [("length", wintypes.DWORD), ("load", wintypes.DWORD)] + [
        (name, ctypes.c_uint64) for name in ("total", "free", "tp", "fp", "tv", "fv", "xv")
    ]


class Desktop:
    def __init__(self, data_folder: Path, on_timer: Callable[[str], None] = lambda _: None) -> None:
        self._apps_file = data_folder / "apps.json"
        self._on_timer = on_timer
        self._apps: dict[str, str] = {}
        self._apps_ready = threading.Event()
        self._process: subprocess.Popen[bytes] | None = None
        self._cancelled = threading.Event()
        self.folders = {name: _known_folder(guid) for name, guid in _KNOWN_FOLDERS.items()}
        # Set by the app: shows Jarvis' own pointer moving to (x, y) before it acts there.
        self.point_at: Callable[[int, int, str], None] = lambda x, y, kind: None
        self._opening: str | None = None
        try:
            self._apps = json.loads(self._apps_file.read_text(encoding="utf-8"))
            self._apps_ready.set()
        except (OSError, ValueError):
            pass
        threading.Thread(target=self._load_apps, daemon=True).start()

    def start_thread(self) -> None:
        """Set up Windows services for the calling thread. Done early so no command waits for it."""
        comtypes.CoInitialize()
        uia = comtypes.client.GetModule("UIAutomationCore.dll")
        self._uia = comtypes.client.CreateObject(uia.CUIAutomation, interface=uia.IUIAutomation)
        self._cache = self._uia.CreateCacheRequest()
        for prop in (uia.UIA_NamePropertyId, uia.UIA_ControlTypePropertyId, uia.UIA_BoundingRectanglePropertyId):
            self._cache.AddProperty(prop)
        self._on_screen = self._uia.CreatePropertyCondition(uia.UIA_IsOffscreenPropertyId, False)

    def cancel(self) -> None:
        self._cancelled.set()
        if process := self._process:
            process.kill()

    # Windows

    def window_id(self) -> int | None:
        return _user32.GetForegroundWindow()

    def window_title(self) -> str:
        return _title(self.window_id())

    def full_screen_app(self) -> bool:
        """True while something like a video or a game fills the whole screen."""
        hwnd = self.window_id()
        name = ctypes.create_unicode_buffer(64)
        if not hwnd or not _user32.GetClassNameW(hwnd, name, 64) or name.value in ("Progman", "WorkerW", "Shell_TrayWnd"):
            return False
        window, monitor = wintypes.RECT(), _MonitorInfo(ctypes.sizeof(_MonitorInfo))
        if not _user32.GetWindowRect(hwnd, ctypes.byref(window)):
            return False
        if not _user32.GetMonitorInfoW(_user32.MonitorFromWindow(hwnd, 2), ctypes.byref(monitor)):
            return False
        screen = monitor.monitor
        return (window.left, window.top, window.right, window.bottom) == (screen.left, screen.top, screen.right, screen.bottom)

    def focus(self, hwnd: int | None) -> bool:
        if not hwnd:
            return False
        if _user32.IsIconic(hwnd):
            _user32.ShowWindow(hwnd, 9)
        win_input.nudge()
        _user32.SetForegroundWindow(hwnd)
        return _wait(lambda: self.window_id() == hwnd, 1)

    def wait_for_window(self, before: int | None, stopped: threading.Event, title: str = "", timeout: float = 25) -> None:
        """Wait until something new is in front, so the next step goes to it.

        `title` is the front window's title before the action.
        """
        opening, self._opening = self._opening, None
        began = time.monotonic()

        def arrived() -> bool:
            if stopped.is_set() or self.window_id() not in (None, 0, before):
                return True
            # A new tab in a browser that was already in front changes the title, not the window.
            # Other titles change by themselves, such as a chat's unread count, so an app has to match.
            if before and self.window_title() != title:
                if not opening:
                    return True
                try:
                    if self._find_window(opening) == before:
                        return True
                except ActionError:
                    pass
            # Windows sometimes opens an app behind the current window. Bring it forward.
            if opening and time.monotonic() - began > 1.5:
                try:
                    hwnd = self._find_window(opening)
                except ActionError:
                    return False
                return hwnd != before and self.focus(hwnd)
            return False

        # Apps can take a long time to start on a slow laptop.
        if not _wait(arrived, timeout, every=0.1):
            raise ActionError("It did not come to the front, so I stopped there.")
        # The window exists a moment before it accepts typing.
        time.sleep(0.25)

    def window(self, action: str, name: str | None = None) -> str:
        if action == "show_desktop":
            win_input.press("win+d")
            return "Showing the desktop."
        hwnd = self._find_window(name) if name else self.window_id()
        if not hwnd:
            raise ActionError("There is no window to use.")
        if action in ("left", "right"):
            self.focus(hwnd)
            win_input.press(f"win+{action}")
        elif action == "switch":
            if not self.focus(hwnd):
                raise ActionError(f"Windows would not switch to {name}.")
        elif action == "close":
            _user32.PostMessageW(hwnd, 0x0010, 0, 0)
        else:
            _user32.ShowWindow(hwnd, {"minimize": 6, "maximize": 3, "restore": 9}[action])
        return "Done."

    def _find_window(self, name: str) -> int:
        best, best_score = 0, 0.0
        for hwnd in _windows():
            app = _program(hwnd)
            if best_match(name, [app]):
                points = 1.0
            else:
                # Titles read "document - app", so match each part.
                points = max(score(name, part) for part in [*_title(hwnd).split(" - "), _title(hwnd)])
            if points > best_score:
                best, best_score = hwnd, points
        if best_score < 0.7:
            raise ActionError(f"I can't find an open window called {name}.")
        return best

    # Apps and web

    def _load_apps(self) -> None:
        try:
            command = powershell("Get-StartApps | ConvertTo-Json -Compress")
            done = subprocess.run(command, capture_output=True, timeout=60, creationflags=NO_WINDOW, check=True)
            found = json.loads(done.stdout.decode("utf-8", "replace"))
            found = found if isinstance(found, list) else [found]
            self._apps = {a["Name"]: a["AppID"] for a in found}
            self._apps_file.parent.mkdir(parents=True, exist_ok=True)
            self._apps_file.write_text(json.dumps(self._apps), encoding="utf-8")
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
        finally:
            self._apps_ready.set()

    def open_app(self, name: str) -> str:
        self._apps_ready.wait(10)
        match = best_match(name, self._apps)
        if match is None:
            raise ActionError(f"I can't find an app called {name}.")
        _start(f"shell:AppsFolder\\{self._apps[match]}")
        self._opening = match
        return f"Opening {match}."

    def open_url(self, url: str) -> str:
        if "://" not in url:
            url = f"https://{url}"
        try:
            parts = urlsplit(url)
            # Reading the port rejects things like "ms-settings:display".
            valid = parts.scheme in ("http", "https") and parts.hostname and parts.port != 0
        except ValueError:
            valid = False
        if not valid:
            raise ActionError("I can only open web addresses.")
        webbrowser.open(url)
        return f"Opening {parts.hostname.removeprefix('www.')}."

    def youtube(self, query: str, action: str = "search") -> str:
        """Search YouTube the way a person would, so the user can watch it happen."""
        self._cancelled.clear()
        if not _on_youtube(self.window_id()):  # reuse a YouTube tab that is already in front
            webbrowser.open("https://www.youtube.com")
        if not _wait(lambda: self._cancelled.is_set() or self._youtube_in_front(), 25, every=0.3):
            raise ActionError("YouTube did not open in time.")
        self._check_cancelled()
        results = lambda: self._cancelled.is_set() or query.lower()[:20] in self.window_title().lower()  # noqa: E731
        # "/" jumps to YouTube's search box once the page is ready for it.
        if _wait(lambda: self._cancelled.is_set() or self._press_until_typing("/"), 8, every=0.6):
            self._check_cancelled()
            win_input.press("ctrl+a")  # replace anything already in the box
            self.type_text(query)
            self._check_cancelled()
            if not _on_youtube(self.window_id()):
                raise ActionError("Another window came to the front, so I stopped there.")
            win_input.press("enter")
        loaded = _wait(results, 8, every=0.3)
        self._check_cancelled()
        if not loaded:
            # Typing where the user can watch did not work out, so go straight to the results.
            webbrowser.open(SEARCH["youtube"] + quote_plus(query))
            if not _wait(results, 15, every=0.3):
                raise ActionError("The search results did not load.")
            self._check_cancelled()
        if action == "search":
            return f"Here are YouTube results for {query}."
        try:
            if action == "channel":
                self._click_first(lambda label, kind: kind == 50005 and label.lower() in (query.lower(), f"go to channel {query.lower()}"))
                return f"Opening {query}'s channel."
            words = query.lower().split()
            # Video titles are long links. Best is one with all the words, then any of them, then the first.
            video = lambda label, kind: kind == 50005 and len(label) > max(20, len(query) + 8)  # noqa: E731
            for fits in (all, any, lambda found: True):
                try:
                    self._click_first(lambda label, kind: video(label, kind) and fits(w in label.lower() for w in words), 4)
                    return f"Playing {query}."
                except ActionError:
                    continue
            raise ActionError("No video to play.")
        except ActionError:
            return f"Here are YouTube results for {query}. I couldn't pick one."

    def _click_first(self, wanted: Callable[[str, int], bool], timeout: float = 8) -> None:
        """Click the first control that fits, waiting for a page that is still loading."""
        found = None

        def look() -> bool:
            nonlocal found
            found = next(
                (rect for label, kind, rect in self._controls() if label and rect.bottom > rect.top and wanted(label.strip(), kind)),
                None,
            )
            return found is not None or self._cancelled.is_set()

        if not _wait(look, timeout, every=0.4) or found is None:
            raise ActionError("I couldn't find it on the page.")
        self._check_cancelled()
        x, y = (found.left + found.right) // 2, (found.top + found.bottom) // 2
        self.point_at(x, y, "click")
        _input(lambda: win_input.click(x, y))

    def _check_cancelled(self) -> None:
        if self._cancelled.is_set():
            raise Stopped

    def _youtube_in_front(self) -> bool:
        if _on_youtube(self.window_id()):
            return True
        page = next((hwnd for hwnd in _windows() if _on_youtube(hwnd)), None)
        return page is not None and self.focus(page)

    def _press_until_typing(self, keys: str) -> bool:
        # Never press keys into another window that has come to the front.
        if not _on_youtube(self.window_id()):
            return False
        if self._typing_here():
            return True
        win_input.press(keys)
        time.sleep(0.2)
        return self._typing_here()

    def _typing_here(self) -> bool:
        """Whether the keyboard is in the page's search box, not the browser's address bar.

        Web search boxes often call themselves combo boxes.
        """
        try:
            focused = self._uia.GetFocusedElement()
            name = (focused.CurrentName or "").strip().lower()
            return focused.CurrentControlType in (50003, 50004) and name.startswith("search")
        except (OSError, comtypes.COMError):
            return False

    def web_search(self, query: str, site: str = "google") -> str:
        webbrowser.open(SEARCH[site] + quote_plus(query))
        return f"Searching for {query}."

    def compose_email(self, to: str = "", subject: str = "", body: str = "") -> str:
        _start(f"mailto:{quote(to, safe='@,')}?subject={quote(subject)}&body={quote(body)}")
        return "The draft is ready for you to check."

    # Sound, screen and power

    def _volume(self) -> Any:
        from pycaw.pycaw import AudioUtilities

        try:
            return AudioUtilities.GetSpeakers().EndpointVolume
        except (OSError, comtypes.COMError, AttributeError):
            raise ActionError("I can't find a speaker.") from None

    def set_volume(self, level: int) -> str:
        level = max(0, min(100, level))
        volume = self._volume()
        volume.SetMasterVolumeLevelScalar(level / 100, None)
        if level:
            volume.SetMute(0, None)
        return f"Volume {level}."

    def change_volume(self, delta: int) -> str:
        return self.set_volume(round(self._volume().GetMasterVolumeLevelScalar() * 100) + delta)

    def mute(self, on: bool) -> str:
        self._volume().SetMute(int(on), None)
        return "Muted." if on else "Sound on."

    def _brightness(self) -> tuple[int, Callable[[int], None]]:
        try:
            wmi = comtypes.client.CoGetObject("winmgmts:root/wmi", dynamic=True)
            current = next(iter(wmi.ExecQuery("SELECT * FROM WmiMonitorBrightness"))).CurrentBrightness
            methods = next(iter(wmi.ExecQuery("SELECT * FROM WmiMonitorBrightnessMethods")))
        except (OSError, comtypes.COMError, StopIteration, AttributeError):
            raise ActionError("This screen does not let me change its brightness.") from None
        return current, lambda level: methods.WmiSetBrightness(0, level)

    def set_brightness(self, level: int) -> str:
        level = max(0, min(100, level))
        self._brightness()[1](level)
        return f"Brightness {level}."

    def change_brightness(self, delta: int) -> str:
        current, change = self._brightness()
        level = max(0, min(100, current + delta))
        change(level)
        return f"Brightness {level}."

    def media(self, action: str) -> str:
        win_input.press(action)
        return "Done."

    def power(self, action: str) -> str:
        if action == "lock":
            _user32.LockWorkStation()
        elif action == "sleep":
            subprocess.Popen(["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"], creationflags=NO_WINDOW)
        else:
            flags = {"shutdown": ["/s", "/t", "5"], "restart": ["/r", "/t", "5"], "sign_out": ["/l"]}[action]
            subprocess.Popen(["shutdown.exe", *flags], creationflags=NO_WINDOW)
        return "Okay."

    def system_info(self, topic: str) -> str:
        now = datetime.now()
        if topic == "time":
            return f"It's {now.strftime('%I:%M %p').lstrip('0')}."
        if topic == "date":
            return f"It's {now:%A}, {now.day} {now:%B %Y}."
        if topic == "battery":
            status = _PowerStatus()
            _kernel32.GetSystemPowerStatus(ctypes.byref(status))
            if status.percent == 255:
                return "This computer has no battery."
            return f"Battery is at {status.percent}%{', charging' if status.plugged_in == 1 else ''}."
        if topic == "memory":
            memory = _MemoryStatus(length=ctypes.sizeof(_MemoryStatus))
            _kernel32.GlobalMemoryStatusEx(ctypes.byref(memory))
            return f"{memory.load}% of memory is in use."
        disk = shutil.disk_usage(Path.home().anchor)
        return f"{disk.free // 10**9} GB free of {disk.total // 10**9}."

    def set_timer(self, seconds: int, label: str = "") -> str:
        if not 0 < seconds <= 86400:
            raise ActionError("Timers can be up to 24 hours.")
        timer = threading.Timer(seconds, self._on_timer, [label])
        timer.daemon = True
        timer.start()
        amount, unit = (seconds // 60, "minute") if seconds % 60 == 0 else (seconds, "second")
        return f"Timer set for {amount} {unit}{'' if amount == 1 else 's'}."

    # Typing, clicking and reading

    def type_text(self, text: str) -> str:
        try:
            rect = self._uia.GetFocusedElement().CurrentBoundingRectangle
            if rect.right > rect.left and rect.bottom > rect.top:
                self.point_at(rect.left + min(24, (rect.right - rect.left) // 2), (rect.top + rect.bottom) // 2, "type")
        except (OSError, comtypes.COMError, ValueError):
            pass
        _input(lambda: win_input.type_text(text))
        return "Typed."

    def press_keys(self, keys: str) -> str:
        _input(lambda: win_input.press(keys))
        return "Done."

    def scroll(self, direction: str, amount: int = 5) -> str:
        rect = wintypes.RECT()
        if not _user32.GetWindowRect(self.window_id(), ctypes.byref(rect)):
            raise ActionError("There is no window to scroll.")
        x, y = (rect.left + rect.right) // 2, (rect.top + rect.bottom) // 2
        self.point_at(x, y, "scroll")
        clicks = max(1, min(50, abs(amount)))
        _input(lambda: win_input.scroll(x, y, clicks if direction == "up" else -clicks))
        return "Done."

    def _controls(self) -> list[tuple[str, int, Any]]:
        """Name, type and position of everything visible in the current window."""
        hwnd = self.window_id()
        if not hwnd:
            return []
        try:
            window = self._uia.ElementFromHandle(hwnd)
            # One call fetches the whole window, instead of one call per control.
            found = window.FindAllBuildCache(4, self._on_screen, self._cache)
            items = [found.GetElement(i) for i in range(min(found.Length, 5000))]
            return [(i.CachedName, i.CachedControlType, i.CachedBoundingRectangle) for i in items]
        except (OSError, comtypes.COMError, ValueError):
            return []

    def click(self, name: str) -> str:
        found = None

        def look() -> bool:
            nonlocal found
            best = 0.7
            for label, kind, rect in self._controls():
                if not label or rect.right <= rect.left or rect.bottom <= rect.top or kind in _CONTAINERS:
                    continue
                points = score(name, label) + (0.05 if kind in _CLICKABLE else 0)
                if points > best:
                    found, best = (label, rect), points
            return found is not None

        # A page that has just opened may need a moment.
        if not _wait(look, 2, every=0.2) or found is None:
            raise ActionError(f"I can't see {name} in this window.")
        label, rect = found
        x, y = (rect.left + rect.right) // 2, (rect.top + rect.bottom) // 2
        self.point_at(x, y, "click")
        _input(lambda: win_input.click(x, y))
        return f"Clicked {label}."

    def read_screen(self) -> str:
        lines, seen = [], set()
        for label, kind, _ in self._controls():
            label = " ".join((label or "").split())[:100]
            if label and kind in _CONTROL_NAMES and label not in seen:
                seen.add(label)
                lines.append(f"{_CONTROL_NAMES[kind]}: {label}")
        title = self.window_title()
        if not lines:
            return f"{title or 'This window'} has nothing I can read."
        return "\n".join([f"Window: {title}", *lines[:120]])

    def screenshot(self) -> str:
        folder = self.folders["pictures"] / "Screenshots"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"Jarvis {datetime.now():%Y-%m-%d %H%M%S}.png"
        try:
            ImageGrab.grab(all_screens=True).save(path)
        except OSError:
            raise ActionError("I couldn't take a screenshot.") from None
        return "Screenshot saved in Pictures."

    # Files

    def _path(self, text: str, must_exist: bool = True) -> Path:
        path = resolve_path(text, self.folders)
        if must_exist and not path.exists():
            raise ActionError(f"I can't find {path}.")
        return path

    def find_files(self, query: str) -> str:
        words = query.lower().split()
        found: list[tuple[float, str]] = []
        self._cancelled.clear()
        deadline = time.monotonic() + 3
        for folder in dict.fromkeys(self.folders.values()):
            for root, folders, files in os.walk(folder):
                folders[:] = [f for f in folders if not f.startswith((".", "$")) and f != "node_modules"]
                for name in [*files, *folders]:
                    if all(w in name.lower() for w in words):
                        path = os.path.join(root, name)
                        try:
                            found.append((os.path.getmtime(path), path))
                        except OSError:
                            continue
                if time.monotonic() > deadline or self._cancelled.is_set():
                    break
        if not found:
            return f"I found no files named {query}."
        found.sort(reverse=True)
        return "Newest first:\n" + "\n".join(path for _, path in found[:10])

    def open_path(self, path: str) -> str:
        real = self._path(path)
        _start(str(real))
        return f"Opening {real.name}."

    def create_folder(self, path: str) -> str:
        real = self._path(path, must_exist=False)
        if real.exists():
            raise ActionError(f"{real.name} already exists.")
        _file_change(lambda: real.mkdir(parents=True))
        return f"Created {real.name}."

    def move_file(self, source: str, destination: str) -> str:
        real, target = self._path(source), self._path(destination, must_exist=False)
        self._refuse_protected(real)
        if target.is_dir():
            target /= real.name
        if target.exists():
            raise ActionError(f"There is already a {target.name} there, so I left both alone.")
        _file_change(lambda: shutil.move(real, target))
        return f"Moved {real.name}."

    def delete_file(self, path: str) -> str:
        real = self._path(path)
        self._refuse_protected(real)
        source = ctypes.create_unicode_buffer(str(real) + "\0")
        # Delete, keep an undo copy, no dialogs, but warn if it would be permanent.
        operation = _FileOperation(func=3, source=ctypes.addressof(source), flags=0x40 | 0x10 | 0x4 | 0x400 | 0x4000)
        if _shell32.SHFileOperationW(ctypes.byref(operation)) or operation.aborted or real.exists():
            raise ActionError(f"Windows would not delete {real.name}.")
        return f"{real.name} is in the Recycle Bin."

    def _refuse_protected(self, path: Path) -> None:
        protected = [Path.home(), Path(os.environ["SystemRoot"]), *self.folders.values()]
        if is_protected(path, protected):
            raise ActionError("I won't move or delete that folder.")

    # Commands

    def run_command(self, command: str) -> str:
        self._cancelled.clear()
        self._process = subprocess.Popen(
            powershell(command), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
            creationflags=NO_WINDOW, cwd=Path.home(),
        )
        try:
            output, _ = self._process.communicate(timeout=60)
            code = self._process.returncode
        except subprocess.TimeoutExpired:
            self._process.kill()
            raise ActionError("That command took over a minute, so I stopped it.") from None
        finally:
            self._process = None
        text = output.decode("utf-8", "replace").strip()[:4000]
        if code:
            raise ActionError(f"The command failed. {text[:300]}")
        return text or "Done."


def _on_youtube(hwnd: int | None) -> bool:
    """Whether this window is a browser showing YouTube, so keys pressed there are safe."""
    name = ctypes.create_unicode_buffer(64)
    if not hwnd or not _user32.GetClassNameW(hwnd, name, 64):
        return False
    return name.value in _BROWSER_CLASSES and is_youtube_title(_title(hwnd))


def _wait(check: Callable[[], bool], timeout: float, every: float = 0.03) -> bool:
    deadline = time.monotonic() + timeout
    while not check():
        if time.monotonic() > deadline:
            return False
        time.sleep(every)
    return True


def _start(target: str) -> None:
    try:
        os.startfile(target)
    except OSError:
        raise ActionError("Windows could not open that.") from None


def _input(send: Callable[[], None]) -> None:
    try:
        send()
    except ValueError as error:
        raise ActionError(str(error)) from None
    except OSError:
        raise ActionError("Windows blocked that. The app may be running as administrator.") from None


def _file_change(change: Callable[[], object]) -> None:
    try:
        change()
    except OSError as error:
        raise ActionError(f"Windows would not do that: {error.strerror or error}") from None


def _known_folder(guid: str) -> Path:
    # Asking Windows matters: OneDrive often moves Desktop and Documents.
    pointer = ctypes.c_wchar_p()
    _shell32.SHGetKnownFolderPath(ctypes.byref(comtypes.GUID(guid)), 0, None, ctypes.byref(pointer))
    return Path(pointer.value or Path.home())


def _title(hwnd: int | None) -> str:
    buffer = ctypes.create_unicode_buffer(512)
    if hwnd:
        _user32.GetWindowTextW(hwnd, buffer, 512)
    return buffer.value


def _pid(hwnd: int) -> int:
    pid = wintypes.DWORD()
    _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def _windows() -> list[int]:
    """Open windows a person can see, front to back, without Jarvis itself."""
    found: list[int] = []

    def visit(hwnd: int, _: int) -> bool:
        cloaked = wintypes.DWORD()
        _dwmapi.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(cloaked), 4)
        if _user32.IsWindowVisible(hwnd) and not cloaked.value and _title(hwnd) and _pid(hwnd) != os.getpid():
            found.append(hwnd)
        return True

    _user32.EnumWindows(_EnumProc(visit), 0)
    return found


def _program(hwnd: int) -> str:
    """The program behind a window, such as "chrome"."""
    handle = _kernel32.OpenProcess(0x1000, False, _pid(hwnd))
    if not handle:
        return ""
    try:
        buffer, size = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
        _kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size))
        return Path(buffer.value).stem
    finally:
        _kernel32.CloseHandle(handle)
