# Macro Recorder

A lightweight keyboard and mouse macro recorder for Windows, built with Python and Tkinter. The interface is in Spanish.

## Features

- Record and replay keyboard, mouse and scroll actions.
- Set the number of repetitions or loop forever.
- Playback speed from 0.5x to 4x.
- Edit macros with the built-in editor.
- Multiple monitor and display scaling support.
- Window minimizes during playback.

## Requirements

- Windows
- Python 3.10 or later
- `pynput`

## Installation

```bash
git clone https://github.com/Hydryzen/macro-recorder.git
cd macro-recorder
pip install pynput
```

## Usage

```bash
python main.py
```

| Shortcut | Action |
|---|---|
| `F1` | Start recording |
| `F2` | Stop recording |
| `Ctrl + Alt + Esc` | Stop playback |

Macros are saved as JSON files in the current working directory.

## Macro editor

- Add, edit, delete and undo deletion of events.
- Filter by movements, clicks or keys.
- Capture new coordinates with a click.
- Save changes or save as a new file.
