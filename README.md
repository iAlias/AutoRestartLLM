# AutoRestartLLM

**A portable Windows watchdog that keeps Claude Code running through rate limits, unattended.**

[![Platform](https://img.shields.io/badge/platform-Windows-0078d6)](#requirements)
[![Python](https://img.shields.io/badge/Python-3.9%2B-3776ab)](https://www.python.org/)
[![Build](https://img.shields.io/badge/build-PyInstaller-informational)](#building-the-portable-exe)
[![License](https://img.shields.io/badge/license-MIT-green)](LICENSE)

🇮🇹 [Leggi in italiano](README.it.md)

**AutoRestartLLM** is a portable Windows automation tool that keeps
[Claude Code](https://docs.anthropic.com/en/docs/claude-code) running
continuously — even after a rate limit. It automatically sends a resume
message when a session starts, monitors the output for rate-limit signals,
waits the correct amount of time (parsing the reset time directly from
Claude's message when available), and restarts the session without any
manual intervention.

---

## Contents

- [Features](#features)
- [Quick start](#quick-start)
- [Configuration](#configuration)
- [Building the portable .exe](#building-the-portable-exe)
- [How it works](#how-it-works)
- [Run modes](#run-modes)
- [Logging](#logging)
- [Windows tips for stability](#windows-tips-for-stability)
- [Development](#development)
- [Requirements](#requirements)
- [License](#license)

---

## Features

| Feature | Details |
|---|---|
| **Portable .exe** | Single file, no installation required |
| **Per-project use** | Drop the tool into any project folder and run it there |
| **Auto-restart** | Detects `rate limit`, `quota exceeded`, `you've hit your limit`, etc. |
| **Smart wait time** | Parses the exact reset time from Claude's message; falls back to a configurable default |
| **Context injection** | Reads `context.txt` and appends it to the resume message |
| **Two run modes** | *Pipe mode* (default, full monitoring) and *window mode* (new CMD window + pyautogui) |
| **Configurable** | All settings live in the `CONFIG` dict at the top of `main.py` |
| **Logging** | Everything written to `claude_auto.log` in the project folder |

---

## Quick start

### 1. Prerequisites

- Windows 10 / 11
- Python 3.9+ (only needed if not using the pre-built `.exe`)
- [Claude Code CLI](https://docs.anthropic.com/en/docs/claude-code) installed and available on `PATH`

### 2. Install Python dependencies

```bash
pip install -r requirements.txt
```

### 3. Place the tool in your project folder

```
my-project/
├── main.py          ← AutoRestartLLM
├── context.txt      ← (optional) extra context sent to Claude on every restart
└── ... your project files ...
```

### 4. (Optional) Create `context.txt`

If a `context.txt` file is present in the same folder as the tool, its
content is appended to the resume message:

```
You are working on a Python REST API.
The main entry point is src/app.py.
Always write type hints and docstrings.
```

### 5. Run

```bash
python main.py
```

Or double-click the `.exe` if you have built it (see below).

---

## Configuration

Open `main.py` and edit the `CONFIG` dictionary near the top of the file.
All options are documented inline; the most important ones are:

| Key | Default | Description |
|---|---|---|
| `claude_command` | `"claude"` | The Claude CLI executable name / path |
| `continue_message` | `"continua da dove ti eri fermato"` | Message sent on every session start |
| `default_wait_hours` | `5` | Hours to wait when the reset time cannot be parsed |
| `claude_startup_delay_seconds` | `5` | Seconds to wait for Claude to initialise before sending the message |
| `context_file` | `"context.txt"` | Optional context file name |
| `log_file` | `"claude_auto.log"` | Log file name |
| `rate_limit_patterns` | see file | List of strings that trigger a restart |
| `max_restarts` | `0` (unlimited) | Set to a positive number to cap restarts |
| `open_new_window` | `False` | `True` = new CMD window + pyautogui typing |

---

## Building the portable .exe

### Install PyInstaller

```bash
pip install pyinstaller
```

### Build

```bash
pyinstaller --onefile main.py
```

The resulting executable is at:

```
dist/main.exe
```

Copy `dist/main.exe` to your project folder alongside an optional
`context.txt`. No Python installation is required on the target machine.

> [!TIP]
> Add `--icon=youricon.ico` to the `pyinstaller` command to set a custom icon.

---

## How it works

```
┌─────────────────────────────────────────────────┐
│  AutoRestartLLM starts                          │
│  ↓                                              │
│  Load context.txt (if present)                  │
│  ↓                                              │
│  Launch:  claude                                │
│  Wait claude_startup_delay_seconds              │
│  Send:    "continua da dove ti eri fermato"     │
│           + context (if any)                    │
│  ↓                                              │
│  Monitor output line by line                    │
│  ┌──────────────────────────────────────────┐   │
│  │ rate limit detected?                     │   │
│  │  YES → parse reset time from message     │   │
│  │         (or use default_wait_hours)      │   │
│  │         stop session                     │   │
│  │         wait (with countdown)            │   │
│  │         restart ──────────────────────── ┘   │
│  │  NO  → session ended normally → exit    │   │
│  └──────────────────────────────────────────┘   │
└─────────────────────────────────────────────────┘
```

### Rate-limit detection

AutoRestartLLM watches every line of Claude's output (ANSI codes stripped)
for any of these patterns (case-insensitive):

- `rate limit`
- `try again later`
- `quota exceeded`
- `you've hit your limit`
- `too many requests`

When a pattern is matched it also tries to parse the precise reset time from
messages like:

```
You've hit your limit · resets 7:10pm (Europe/Rome)
```

If the time is found, the tool waits exactly until that time (plus a
5-minute safety buffer). Otherwise it waits `default_wait_hours`.

---

## Run modes

### Pipe mode (default, `open_new_window = False`)

Claude runs as a child process of AutoRestartLLM with its stdin/stdout
piped. Output is echoed to your terminal in real time and simultaneously
scanned for rate-limit signals. Input is sent via the pipe — no GUI
automation needed.

**Recommended for most users.**

### Window mode (`open_new_window = True`)

Requires `pyautogui` and `pygetwindow`.

AutoRestartLLM opens a *new* CMD window and types the resume message using
`pyautogui` keyboard simulation. Useful if Claude Code requires a full TTY
or its TUI does not work with piped I/O.

> [!WARNING]
> In window mode, rate-limit detection via output monitoring is not
> available. The tool waits for the process to exit and does not
> auto-restart on rate limits.

---

## Logging

All events are written to `claude_auto.log` in the tool's folder:

```
2025-01-15 09:00:00 [INFO    ] AutoRestartLLM v1.0
2025-01-15 09:00:00 [INFO    ] Working directory : C:\projects\my-app
2025-01-15 09:00:05 [INFO    ] Claude started (PID 12345)
2025-01-15 09:00:10 [INFO    ] → Sent: 'continua da dove ti eri fermato'
2025-01-15 12:34:56 [WARNING ] Rate-limit signal detected: 'you've hit your limit · resets 2:10pm (Europe/Rome)'
2025-01-15 12:34:56 [INFO    ] Parsed reset time: 2:10PM (Europe/Rome) → wait 1h 35m
2025-01-15 14:10:00 [INFO    ] Restart #1
```

---

## Windows tips for stability

1. **Add Claude to `PATH`** — open *System Properties → Environment Variables*
   and ensure the folder containing `claude.exe` is listed.
2. **Run as Administrator** if window focus (`pygetwindow.activate()`) fails.
3. **Disable power-saving** — set your power plan to *High Performance* to
   prevent the PC from sleeping during long waits.
4. **Antivirus exclusion** — add the tool folder to your AV exclusion list
   to avoid false positives on the `.exe` or on `pyautogui`'s keyboard
   hooks.
5. **pyautogui failsafe** — quickly move the mouse to the top-left corner of
   the screen to abort pyautogui in an emergency.

---

## Development

### Running tests

```bash
pip install pytest
python -m pytest tests/ -v
```

### Project structure

```
AutoRestartLLM/
├── main.py              # Main automation script
├── requirements.txt     # Python dependencies
├── tests/
│   └── test_main.py     # Unit tests
├── .gitignore
└── README.md
```

---

## Requirements

- Windows 10 / 11
- Python 3.9+ (only needed if not using the pre-built `.exe`)
- [Claude Code CLI](https://docs.anthropic.com/en/docs/claude-code) installed and available on `PATH`
- Optional, for *window mode*: `pyautogui`, `pygetwindow`, `pywin32` (installed automatically via `requirements.txt` on Windows)

---

## License

[MIT](LICENSE) © 2026 iAlias
