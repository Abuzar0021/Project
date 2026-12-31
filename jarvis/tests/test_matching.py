from pathlib import Path, PureWindowsPath

import pytest

from jarvis.engine import ActionError
from jarvis.matching import best_match, is_protected, resolve_path

APPS = [
    "Google Chrome", "Microsoft Edge", "Notepad", "Notepad++", "Uninstall Spotify", "Spotify", "Visual Studio Code",
    "Visual Studio 2022", "Word", "WordPad", "File Explorer", "WhatsApp", "Python 3.12 Manuals",
]


@pytest.mark.parametrize(
    ("said", "app"),
    [
        ("chrome", "Google Chrome"), ("notepad", "Notepad"), ("spotify", "Spotify"), ("vs code", "Visual Studio Code"),
        ("word", "Word"), ("what's app", "WhatsApp"), ("spotfy", "Spotify"), ("explorer", "File Explorer"),
        ("photoshop", None), ("", None),
    ],
)
def test_best_match(said, app):
    assert best_match(said, APPS) == app


def test_paths(tmp_path):
    folders = {"desktop": Path("/home/me/OneDrive/Desktop")}
    assert resolve_path("Desktop\\Trip/a.txt", folders) == folders["desktop"] / "Trip/a.txt"
    assert resolve_path(str(tmp_path / "x"), folders) == tmp_path / "x"
    for bad in ("notes.txt", "Desktop/../../secret", ""):
        with pytest.raises(ActionError):
            resolve_path(bad, folders)


def test_important_folders_are_protected():
    w = PureWindowsPath
    keep = [w("C:/Users/me"), w("C:/Users/me/Documents"), w("C:/Windows")]
    for path in ("C:/", "C:/Users", "C:/Users/me", "C:/Users/me/Documents"):
        assert is_protected(w(path), keep)
    assert not is_protected(w("C:/Users/me/Documents/old.txt"), keep)
