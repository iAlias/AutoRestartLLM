#!/usr/bin/env python3
"""
AutoRestartLLM - main.py

Automated Claude Code restart tool for Windows.
Automatically resumes Claude Code sessions after rate limits are hit.

USAGE
-----
1. Place this file (or the .exe built with PyInstaller) in your project folder.
2. Optionally create a ``context.txt`` file with additional context you want
   prepended to the "continua" message.
3. Run:
       python main.py
   or double-click the .exe

BUILD A PORTABLE .EXE
----------------------
Install the build tools once:
    pip install pyinstaller pyautogui pygetwindow pywin32

Then build (from this folder):
    pyinstaller --onefile main.py

The resulting ``dist/main.exe`` is fully self-contained.

CONFIGURATION
-------------
Edit the CONFIG dictionary below to customise any behaviour.
"""

import os
import re
import sys
import time
import logging
import subprocess
import threading
from datetime import datetime, timedelta
from typing import Optional

# ---------------------------------------------------------------------------
# Optional Windows-specific imports
# ---------------------------------------------------------------------------
try:
    import pyautogui  # type: ignore

    pyautogui.FAILSAFE = True  # move mouse to corner to abort
    HAS_PYAUTOGUI = True
except Exception:  # noqa: BLE001 - covers ImportError, KeyError (no DISPLAY), etc.
    HAS_PYAUTOGUI = False

try:
    import pygetwindow as gw  # type: ignore

    HAS_PYGETWINDOW = True
except Exception:  # noqa: BLE001 - covers ImportError and platform-specific errors
    HAS_PYGETWINDOW = False

# ===========================================================================
# CONFIGURATION — edit these values to customise behaviour
# ===========================================================================
CONFIG: dict = {
    # Claude CLI command (must be on PATH)
    "claude_command": "claude",
    # Message sent to Claude when resuming a session
    "continue_message": "continua da dove ti eri fermato",
    # Default wait time in hours after a rate limit (used when the precise
    # reset time cannot be parsed from the rate-limit message)
    "default_wait_hours": 5,
    # Seconds to wait after launching Claude before sending the first message
    "claude_startup_delay_seconds": 5,
    # Optional context file (relative to the tool's directory).
    # If the file exists, its content is appended to the continue message.
    "context_file": "context.txt",
    # Log file (relative to the tool's directory)
    "log_file": "claude_auto.log",
    # Strings that signal a rate limit (case-insensitive substring match)
    "rate_limit_patterns": [
        "rate limit",
        "try again later",
        "quota exceeded",
        "you've hit your limit",
        "too many requests",
    ],
    # Regex to extract the reset time from Claude's rate-limit message.
    # Matches e.g. "resets 7:10pm (Europe/Rome)"
    "reset_time_pattern": r"resets\s+(\d{1,2}:\d{2}\s*(?:am|pm)?)\s*\(([^)]+)\)",
    # Extra safety buffer added to the parsed reset time (seconds)
    "reset_time_buffer_seconds": 300,
    # Maximum number of automatic restarts (0 = unlimited)
    "max_restarts": 0,
    # -----------------------------------------------------------------------
    # Window mode (requires pyautogui + pygetwindow)
    # Set to True  → open Claude in a NEW CMD window; use pyautogui to type.
    # Set to False → run Claude inside the current terminal with piped I/O
    #                (recommended for automation / rate-limit detection).
    # -----------------------------------------------------------------------
    "open_new_window": False,
    # Seconds between keystrokes when typing via pyautogui
    "type_interval": 0.05,
    # How often (seconds) to poll whether Claude is still alive
    "monitor_poll_interval": 1,
    # How often (seconds) to print the countdown during the wait period
    "countdown_update_interval": 60,
}

# ---------------------------------------------------------------------------
# Regex to strip ANSI/VT100 escape sequences from terminal output
# ---------------------------------------------------------------------------
_ANSI_RE = re.compile(r"\x1b(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")

# Maximum characters of a sent message shown in the log (avoids flooding)
_MAX_LOG_MESSAGE_LENGTH = 80

# Windows CreateProcess flag — allocate a new console for the child process
_CREATE_NEW_CONSOLE = 0x00000010


# ===========================================================================
# Utility helpers
# ===========================================================================


def strip_ansi(text: str) -> str:
    """Remove ANSI escape codes from *text*."""
    return _ANSI_RE.sub("", text)


def setup_logging(log_path: str) -> logging.Logger:
    """Return a logger that writes DEBUG to *log_path* and INFO to stdout."""
    logger = logging.getLogger("AutoRestartLLM")
    logger.setLevel(logging.DEBUG)

    fmt = logging.Formatter(
        "%(asctime)s [%(levelname)-8s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    fh = logging.FileHandler(log_path, encoding="utf-8")
    fh.setLevel(logging.DEBUG)
    fh.setFormatter(fmt)

    ch = logging.StreamHandler(sys.stdout)
    ch.setLevel(logging.INFO)
    ch.setFormatter(fmt)

    logger.addHandler(fh)
    logger.addHandler(ch)
    return logger


def load_context(context_path: str, logger: logging.Logger) -> str:
    """Load the optional context file; return empty string if absent."""
    if not os.path.isfile(context_path):
        logger.debug("Context file not found: %s", context_path)
        return ""
    try:
        with open(context_path, "r", encoding="utf-8") as fh:
            content = fh.read().strip()
        logger.info(
            "Loaded context from '%s' (%d chars)", context_path, len(content)
        )
        return content
    except OSError as exc:
        logger.warning("Could not read context file '%s': %s", context_path, exc)
        return ""


def parse_reset_time(
    line: str,
    pattern: str,
    buffer_seconds: int,
    logger: logging.Logger,
) -> Optional[int]:
    """
    Try to parse the reset time from a rate-limit message.

    Returns the number of seconds to wait (including *buffer_seconds*),
    or ``None`` if the time cannot be extracted.
    """
    match = re.search(pattern, line, re.IGNORECASE)
    if not match:
        return None

    time_str = match.group(1).strip()
    timezone_str = match.group(2).strip()

    try:
        normalised = time_str.upper().replace(" ", "")
        fmt = "%I:%M%p" if ("AM" in normalised or "PM" in normalised) else "%H:%M"
        parsed = datetime.strptime(normalised, fmt)

        now = datetime.now()
        reset_dt = now.replace(
            hour=parsed.hour,
            minute=parsed.minute,
            second=0,
            microsecond=0,
        )
        if reset_dt <= now:
            reset_dt += timedelta(days=1)

        wait_secs = int((reset_dt - now).total_seconds()) + buffer_seconds
        logger.info(
            "Parsed reset time: %s (%s) → wait %dh %dm",
            time_str,
            timezone_str,
            wait_secs // 3600,
            (wait_secs % 3600) // 60,
        )
        return wait_secs
    except (ValueError, OverflowError) as exc:
        logger.warning("Could not parse reset time '%s': %s", time_str, exc)
        return None


def build_message(base: str, context: str) -> str:
    """Combine the *base* continue message with optional *context*."""
    if context:
        return f"{base}\n\n{context}"
    return base


def wait_with_countdown(
    total_seconds: int,
    update_interval: int,
    logger: logging.Logger,
) -> None:
    """Sleep for *total_seconds*, logging progress every *update_interval* s."""
    logger.info(
        "Waiting %dh %dm (%ds) before restarting…",
        total_seconds // 3600,
        (total_seconds % 3600) // 60,
        total_seconds,
    )
    elapsed = 0
    while elapsed < total_seconds:
        remaining = total_seconds - elapsed
        h, rem = divmod(remaining, 3600)
        m, s = divmod(rem, 60)
        logger.info("  Restart in: %02d:%02d:%02d", h, m, s)
        chunk = min(update_interval, remaining)
        time.sleep(chunk)
        elapsed += chunk


def focus_window(title_hint: str, logger: logging.Logger) -> bool:
    """Bring the first window whose title contains *title_hint* to the foreground."""
    if not HAS_PYGETWINDOW:
        logger.warning(
            "pygetwindow not available; cannot focus window automatically."
        )
        return False
    try:
        matches = gw.getWindowsWithTitle(title_hint)
        if not matches:
            logger.warning(
                "No window found with title containing '%s'", title_hint
            )
            return False
        win = matches[0]
        win.activate()
        time.sleep(0.5)
        logger.debug("Focused window: '%s'", win.title)
        return True
    except Exception as exc:  # pylint: disable=broad-except
        logger.warning("Could not focus window: %s", exc)
        return False


def type_message_pyautogui(
    message: str, interval: float, logger: logging.Logger
) -> None:
    """Type *message* into the focused window using pyautogui, then press Enter."""
    if not HAS_PYAUTOGUI:
        logger.error(
            "pyautogui not available; cannot type message. "
            "Install it with: pip install pyautogui"
        )
        return
    try:
        pyautogui.write(message, interval=interval)
        pyautogui.press("enter")
        logger.info("Message sent via pyautogui keyboard simulation.")
    except pyautogui.FailSafeException:
        logger.error(
            "pyautogui failsafe triggered (mouse moved to corner). Aborting."
        )
    except Exception as exc:  # pylint: disable=broad-except
        logger.error("pyautogui error while typing: %s", exc)


# ===========================================================================
# Core session classes
# ===========================================================================


class ClaudeProcess:
    """
    Manages a single Claude CLI process with **piped** I/O (pipe mode).

    A background thread reads Claude's stdout, echoes it to the user's
    console, and checks every line for rate-limit signals.
    """

    def __init__(
        self,
        command: str,
        rate_limit_patterns: list,
        reset_time_pattern: str,
        buffer_seconds: int,
        logger: logging.Logger,
    ) -> None:
        self.command = command
        self._rate_patterns = [p.lower() for p in rate_limit_patterns]
        self._reset_pattern = reset_time_pattern
        self._buffer_seconds = buffer_seconds
        self._logger = logger

        self._proc: Optional[subprocess.Popen] = None
        self._reader: Optional[threading.Thread] = None
        self._active = False

        # Set from the reader thread
        self.rate_limit_detected = False
        self.parsed_wait_seconds: Optional[int] = None

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    def start(self) -> bool:
        """Launch the Claude process. Returns ``True`` on success."""
        self.rate_limit_detected = False
        self.parsed_wait_seconds = None
        self._active = True

        try:
            self._proc = subprocess.Popen(
                [self.command],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
            )
        except FileNotFoundError:
            self._logger.error(
                "Command '%s' not found. "
                "Ensure Claude Code is installed and in PATH.",
                self.command,
            )
            return False
        except OSError as exc:
            self._logger.error("Failed to start '%s': %s", self.command, exc)
            return False

        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()
        self._logger.info("Claude started (PID %d)", self._proc.pid)
        return True

    def send(self, message: str) -> bool:
        """Write *message* followed by a newline to Claude's stdin."""
        if not self.is_alive():
            self._logger.error("Cannot send message: process is not running.")
            return False
        try:
            self._proc.stdin.write(message + "\n")
            self._proc.stdin.flush()
            short = message[:_MAX_LOG_MESSAGE_LENGTH] + (
                "\u2026" if len(message) > _MAX_LOG_MESSAGE_LENGTH else ""
            )
            self._logger.info("\u2192 Sent: %r", short)
            return True
        except BrokenPipeError:
            self._logger.warning(
                "Broken pipe writing to stdin (process may have exited)."
            )
            return False
        except OSError as exc:
            self._logger.error("Error writing to stdin: %s", exc)
            return False

    def stop(self) -> None:
        """Terminate the Claude process."""
        self._active = False
        if self._proc and self._proc.poll() is None:
            try:
                self._proc.terminate()
                self._proc.wait(timeout=5)
                self._logger.info("Claude process terminated.")
            except subprocess.TimeoutExpired:
                self._proc.kill()
                self._logger.warning(
                    "Claude process killed (did not terminate in time)."
                )
            except OSError:
                pass

    def wait(self) -> int:
        """Wait for Claude to exit; return its exit code."""
        if self._proc:
            return self._proc.wait()
        return -1

    def is_alive(self) -> bool:
        """Return ``True`` if the Claude process is still running."""
        return self._proc is not None and self._proc.poll() is None

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _read_loop(self) -> None:
        """Read Claude's stdout line by line (runs in a daemon thread)."""
        try:
            assert self._proc is not None
            for raw in self._proc.stdout:
                if not self._active:
                    break
                line = raw.rstrip("\r\n")
                clean = strip_ansi(line)
                if clean:
                    sys.stdout.write(clean + "\n")
                    sys.stdout.flush()
                self._check_rate_limit(clean)
        except OSError:
            pass  # pipe closed
        finally:
            self._logger.debug("Output reader thread exiting.")

    def _check_rate_limit(self, clean_line: str) -> None:
        """Detect rate-limit signals in *clean_line*."""
        lower = clean_line.lower()
        for pattern in self._rate_patterns:
            if pattern in lower:
                self._logger.warning(
                    "Rate-limit signal detected: %r", clean_line
                )
                self.rate_limit_detected = True
                wait = parse_reset_time(
                    clean_line,
                    self._reset_pattern,
                    self._buffer_seconds,
                    self._logger,
                )
                if wait is not None:
                    self.parsed_wait_seconds = wait
                break


class WindowModeSession:
    """
    Opens Claude in a **new CMD window** and types the message with pyautogui
    (window mode).  Output monitoring is limited to watching the process exit.
    """

    def __init__(
        self,
        command: str,
        continue_msg: str,
        startup_delay: float,
        type_interval: float,
        window_hint: str,
        logger: logging.Logger,
    ) -> None:
        self._command = command
        self._continue_msg = continue_msg
        self._startup_delay = startup_delay
        self._type_interval = type_interval
        self._window_hint = window_hint
        self._logger = logger
        self._proc: Optional[subprocess.Popen] = None

    def start_and_send(self) -> bool:
        """Open a new CMD window running Claude, then send the continue message."""
        try:
            self._proc = subprocess.Popen(
                f'cmd /k "{self._command}"',
                creationflags=_CREATE_NEW_CONSOLE,
                shell=True,
            )
            self._logger.info(
                "Opened new CMD window with Claude (PID %d)", self._proc.pid
            )
        except Exception as exc:  # pylint: disable=broad-except
            self._logger.error("Could not open new CMD window: %s", exc)
            return False

        self._logger.info(
            "Waiting %gs for Claude to start…", self._startup_delay
        )
        time.sleep(self._startup_delay)

        if not focus_window(self._window_hint, self._logger):
            self._logger.warning(
                "Could not focus window; will attempt to type anyway."
            )
            time.sleep(1)

        type_message_pyautogui(
            self._continue_msg, self._type_interval, self._logger
        )
        return True

    def wait(self) -> int:
        if self._proc:
            return self._proc.wait()
        return -1

    def is_alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def stop(self) -> None:
        if self._proc and self._proc.poll() is None:
            try:
                self._proc.terminate()
            except OSError:
                pass


# ===========================================================================
# Main automation loop
# ===========================================================================


def run_automation(config: dict, logger: logging.Logger) -> None:
    """
    Start Claude, send the continue message, monitor for rate limits,
    wait the appropriate amount of time, and restart as needed.
    """
    # Resolve working directory (works both as .py and as frozen .exe)
    if getattr(sys, "frozen", False):
        work_dir = os.path.dirname(sys.executable)
    else:
        work_dir = os.path.dirname(os.path.abspath(__file__))
    os.chdir(work_dir)

    context = load_context(os.path.join(work_dir, config["context_file"]), logger)
    continue_msg = build_message(config["continue_message"], context)

    max_restarts: int = config["max_restarts"]
    restart_count = 0
    open_new_window: bool = config["open_new_window"]

    while True:
        if max_restarts > 0 and restart_count >= max_restarts:
            logger.info(
                "Reached maximum restart limit (%d). Stopping.", max_restarts
            )
            break

        if restart_count > 0:
            logger.info("=" * 50)
            logger.info("Restart #%d", restart_count)
            logger.info("=" * 50)

        # ── Window mode ──────────────────────────────────────────────────────
        if open_new_window:
            if not HAS_PYAUTOGUI:
                logger.error(
                    "open_new_window=True requires pyautogui. "
                    "Install: pip install pyautogui pygetwindow"
                )
                break

            session = WindowModeSession(
                command=config["claude_command"],
                continue_msg=continue_msg,
                startup_delay=config["claude_startup_delay_seconds"],
                type_interval=config["type_interval"],
                window_hint=config["claude_command"],
                logger=logger,
            )
            if not session.start_and_send():
                logger.error("Failed to start window session.")
                break

            logger.info(
                "Monitoring window session (waiting for process exit)…"
            )
            while session.is_alive():
                time.sleep(config["monitor_poll_interval"])
            logger.info("Window session ended.")
            # In window mode rate-limit detection is not available via piped
            # output, so treat any exit as a normal end of session.
            break

        # ── Pipe mode (default) ──────────────────────────────────────────────
        claude = ClaudeProcess(
            command=config["claude_command"],
            rate_limit_patterns=config["rate_limit_patterns"],
            reset_time_pattern=config["reset_time_pattern"],
            buffer_seconds=config["reset_time_buffer_seconds"],
            logger=logger,
        )

        if not claude.start():
            logger.error("Failed to start Claude. Exiting.")
            break

        startup_delay: float = config["claude_startup_delay_seconds"]
        logger.info(
            "Waiting %gs for Claude to initialise…", startup_delay
        )
        time.sleep(startup_delay)

        if not claude.send(continue_msg):
            logger.warning(
                "Could not send continue message (process may have already exited)."
            )

        logger.info("Monitoring Claude session…")
        while claude.is_alive():
            if claude.rate_limit_detected:
                logger.info("Stopping session due to rate limit.")
                claude.stop()
                break
            time.sleep(config["monitor_poll_interval"])

        # Did the session end normally or due to a rate limit?
        if not claude.rate_limit_detected:
            exit_code = claude.wait()
            if exit_code == 0:
                logger.info("Claude exited normally. All done.")
            else:
                logger.warning("Claude exited with code %d.", exit_code)
            break  # stop the loop on any non-rate-limit exit

        # Rate limit: wait, then loop back to restart
        wait_secs = (
            claude.parsed_wait_seconds
            if claude.parsed_wait_seconds
            else int(config["default_wait_hours"] * 3600)
        )
        wait_with_countdown(
            wait_secs,
            config["countdown_update_interval"],
            logger,
        )
        restart_count += 1

    logger.info("AutoRestartLLM finished.")


# ===========================================================================
# Entry point
# ===========================================================================


def main() -> None:
    """Entry point — also called when running as a PyInstaller .exe."""
    if getattr(sys, "frozen", False):
        base_dir = os.path.dirname(sys.executable)
    else:
        base_dir = os.path.dirname(os.path.abspath(__file__))

    log_path = os.path.join(base_dir, CONFIG["log_file"])
    logger = setup_logging(log_path)

    logger.info("=" * 60)
    logger.info("AutoRestartLLM v1.0")
    logger.info("Working directory : %s", base_dir)
    logger.info("Continue message  : %s", CONFIG["continue_message"])
    logger.info("Default wait time : %s hour(s)", CONFIG["default_wait_hours"])
    logger.info("Context file      : %s", CONFIG["context_file"])
    logger.info("Open new window   : %s", CONFIG["open_new_window"])
    logger.info("=" * 60)

    try:
        run_automation(CONFIG, logger)
    except KeyboardInterrupt:
        logger.info("Interrupted by user (Ctrl+C). Exiting.")
    except Exception as exc:  # pylint: disable=broad-except
        logger.critical("Unhandled exception: %s", exc, exc_info=True)
        sys.exit(1)
    finally:
        logger.info("AutoRestartLLM stopped.")


if __name__ == "__main__":
    main()
