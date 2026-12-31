# Jarvis: design

## Intent

A voice and text assistant that lives on a Windows laptop, is ready when the
laptop is, and quickly does what it is told across the whole machine.
**No API, no key, no fees:** everything runs on the laptop.

## Goals

- Starts with Windows and waits in the system tray.
- Called with "Hey Jarvis" or Ctrl+Alt+J, by voice or typing.
- **Fast lane:** common commands run directly, with no AI in the path.
- **Smart lane:** anything else goes to a small open model running locally in
  Ollama, which picks from the same actions as the fast lane.
- It reads and presses on-screen controls through Windows UI Automation, not
  screenshots.
- Acts without asking, except before deleting, sending, buying, installing,
  ending the session, or running a shell command that is not known to be
  read-only.
- Esc twice stops everything. Every action is logged locally.

## Non-goals

macOS and Linux; cloud models; controlling the laptop remotely.

## Anti-goals

- Anything that listens over the network.
- Destroying or sending something without a yes.

## Approaches

1. Claude with the user's API key. Best at hard jobs. Rejected by the user:
   "without any api".
2. **Local rules plus a local model (chosen).** Free and private. Weaker on
   long, vague jobs than a cloud model.
3. Rules only. Fastest and smallest, but only understands set phrases. This is
   what remains if Ollama is not installed.

## Builder's calls

Python 3.11+ and PySide6; faster-whisper for speech; openWakeWord for the wake
word; Windows' own voice for replies. Lives in `jarvis/`, apart from Margin.

## Speed (hard requirement)

- Understanding a common command: under 5 ms, with no AI involved.
- Speech is transcribed at the first short pause (0.35 s). If the words already
  match a command it runs at once; otherwise Jarvis waits for 0.8 s of quiet.
- The speech model, app list and local model are loaded at startup and stay
  loaded.
