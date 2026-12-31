# Jarvis

A voice assistant that lives on your Windows laptop and controls it. Everything
runs on the laptop: no API, no key, no fees. The internet is only used to
download it once, and to open websites you ask for.

## Install

You need Windows 10 or 11, a microphone, 8 GB of memory and about 5 GB of free
disk.

1. Download this repository as a ZIP and extract it.
2. Open the `jarvis` folder and double-click `Install.cmd`.

It installs Python and [Ollama](https://ollama.com) if you do not have them,
downloads the models, sets Jarvis to start with Windows, and starts it.

## Use

Jarvis lives in a small black notch at the top centre of the screen. Say
**"Hey Jarvis"** and the command in one breath, or press **Ctrl+Alt+J** or click
the notch, then talk or type. The notch widens to show what it heard and what it
did, then shrinks back. It steps aside while a video or game fills the screen.
**Press Esc twice to stop everything.**

When Jarvis clicks, types or scrolls, its own blue pointer glides out of the
notch to the spot first, so you can see what it is about to do. Your mouse stays
where you left it.

| Common commands, run straight away | |
| --- | --- |
| Apps and windows | "open Chrome", "switch to Spotify", "close this window", "snap left" |
| YouTube | "play lofi music", "open MrBeast's channel", "search YouTube for cooking videos" |
| Web | "open YouTube", "search for flights to Dubai" |
| Sound and screen | "volume 30", "mute", "next song", "brightness up", "take a screenshot" |
| Typing and clicking | "type hello", "press control S", "click Sign In", "scroll down" |
| Files | "find file invoice", "open downloads", "make a folder called Trip" |
| Laptop | "battery", "what time is it", "timer for ten minutes", "lock", "shut down" |

Join them with "and": "open Notepad and type hello".

Anything else goes to a small AI model on the laptop, which picks from the same
actions. It suits short jobs such as "it's too dark in here". It is much weaker
than ChatGPT or Claude, and will get long or vague jobs wrong. Its speed depends
on the laptop: about a second per step with a recent graphics card, and 5 to 15
seconds on an older two-core laptop. Older graphics cards that Ollama no longer
supports are detected, and the model then runs on the processor.

## What it asks about first

Deleting, sending, buying, installing, shutting down, running a program, and any
command that is not on a short read-only list. Only a clear "yes" counts.
Deleted files go to the Recycle Bin.

These checks go by the names of buttons and windows, so they can miss a button
with an unusual name. Watch it when it works in your bank or email.

## Limits

- English only.
- It cannot control apps running as administrator, or the lock screen.
- Some apps, mostly games, do not tell Windows what is on their screen, so
  "click" cannot find things in them.

## Settings and log

Both are in `%LOCALAPPDATA%\Jarvis`. In `settings.json`:

- `quick_speech_model` (`tiny.en`) hears every request first. Common commands
  run on what it heard.
- `speech_model` (`base.en`) hears anything else again, more carefully, before
  the AI model gets it. `small.en` is more accurate but slower.
- `model` can be any Ollama model that supports tools.
- `cpu_only` is set by itself if the graphics card crashes Ollama.
- `speak` turns the voice off.

`jarvis.log` records each action, which lane handled each request and how long
it took, but not what you say or type.

## Remove

Quit from the tray icon, turn off "Start with Windows" there first, then delete
`%LOCALAPPDATA%\Jarvis` and the Start menu shortcut. Uninstall Ollama from
Windows Settings.

## Develop

```bash
pip install -e ".[dev]"
python -m pytest
```

`tests/test_windows.py` moves the real mouse and types, so do not touch the
keyboard while it runs. It is skipped on other systems.

The "Hey Jarvis" model from openWakeWord is licensed for non-commercial use
only (CC BY-NC-SA 4.0). Check the `lfm3` licence too before using this in a
business.
