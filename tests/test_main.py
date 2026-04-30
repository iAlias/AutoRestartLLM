"""
Unit tests for AutoRestartLLM (main.py).

Run with:
    python -m pytest tests/
    # or
    python -m unittest discover -s tests
"""

import os
import sys
import logging
import tempfile
import unittest
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch, mock_open

# Add the repo root to sys.path so we can import main
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from main import (  # noqa: E402
    strip_ansi,
    load_context,
    parse_reset_time,
    build_message,
    ClaudeProcess,
    CONFIG,
)


# ---------------------------------------------------------------------------
# Shared helper
# ---------------------------------------------------------------------------


def _make_future_time(delta_minutes: int = 60) -> str:
    """Return a time string *delta_minutes* in the future, e.g. '7:30PM'."""
    future = datetime.now() + timedelta(minutes=delta_minutes)
    return future.strftime("%I:%M%p").lstrip("0")


class TestStripAnsi(unittest.TestCase):
    """strip_ansi() must remove VT100 / ANSI escape codes."""

    def test_plain_text_unchanged(self):
        self.assertEqual("hello world", strip_ansi("hello world"))

    def test_colour_codes_removed(self):
        coloured = "\x1b[31mred text\x1b[0m"
        self.assertEqual("red text", strip_ansi(coloured))

    def test_cursor_movement_removed(self):
        self.assertEqual("AB", strip_ansi("\x1b[2JAB\x1b[H"))

    def test_empty_string(self):
        self.assertEqual("", strip_ansi(""))

    def test_multiple_sequences(self):
        text = "\x1b[1m\x1b[32mBold green\x1b[0m normal"
        self.assertEqual("Bold green normal", strip_ansi(text))


class TestLoadContext(unittest.TestCase):
    """load_context() must read the file when present and return '' otherwise."""

    def setUp(self):
        self.logger = logging.getLogger("test")
        self.logger.addHandler(logging.NullHandler())

    def test_file_not_found_returns_empty(self):
        result = load_context("/nonexistent/path/context.txt", self.logger)
        self.assertEqual("", result)

    def test_reads_file_content(self):
        content = "Some project context\nSecond line"
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".txt", delete=False, encoding="utf-8"
        ) as fh:
            fh.write(content)
            tmp_path = fh.name
        try:
            result = load_context(tmp_path, self.logger)
            self.assertEqual(content.strip(), result)
        finally:
            os.unlink(tmp_path)

    def test_strips_leading_trailing_whitespace(self):
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".txt", delete=False, encoding="utf-8"
        ) as fh:
            fh.write("  context  \n\n")
            tmp_path = fh.name
        try:
            result = load_context(tmp_path, self.logger)
            self.assertEqual("context", result)
        finally:
            os.unlink(tmp_path)


class TestParseResetTime(unittest.TestCase):
    """parse_reset_time() must extract wait seconds from rate-limit messages."""

    def setUp(self):
        self.logger = logging.getLogger("test")
        self.logger.addHandler(logging.NullHandler())
        self.pattern = CONFIG["reset_time_pattern"]
        self.buffer = 0  # use zero buffer for predictable test results

    def _make_future_time(self, delta_minutes: int = 60) -> str:
        """Return a time string that is *delta_minutes* in the future."""
        return _make_future_time(delta_minutes)

    def test_no_match_returns_none(self):
        result = parse_reset_time(
            "normal output line", self.pattern, self.buffer, self.logger
        )
        self.assertIsNone(result)

    def test_parses_pm_time(self):
        future_str = self._make_future_time(delta_minutes=90)
        line = f"You've hit your limit · resets {future_str} (Europe/Rome)"
        result = parse_reset_time(line, self.pattern, self.buffer, self.logger)
        self.assertIsNotNone(result)
        # Should be roughly 90 minutes (5400 s) ± 120 s tolerance
        self.assertAlmostEqual(result, 90 * 60, delta=120)

    def test_adds_buffer_seconds(self):
        future_str = self._make_future_time(delta_minutes=60)
        line = f"resets {future_str} (UTC)"
        without_buffer = parse_reset_time(
            line, self.pattern, 0, self.logger
        )
        with_buffer = parse_reset_time(
            line, self.pattern, 300, self.logger
        )
        self.assertIsNotNone(without_buffer)
        self.assertIsNotNone(with_buffer)
        self.assertEqual(with_buffer, without_buffer + 300)

    def test_invalid_time_string_returns_none(self):
        line = "resets INVALID (Europe/Rome)"
        result = parse_reset_time(line, self.pattern, self.buffer, self.logger)
        self.assertIsNone(result)


class TestBuildMessage(unittest.TestCase):
    """build_message() must combine base message and context correctly."""

    def test_no_context(self):
        self.assertEqual("continua", build_message("continua", ""))

    def test_with_context(self):
        result = build_message("continua", "extra context")
        self.assertEqual("continua\n\nextra context", result)

    def test_none_like_empty_context(self):
        result = build_message("hello", "")
        self.assertEqual("hello", result)


class TestClaudeProcessRateLimitDetection(unittest.TestCase):
    """ClaudeProcess._check_rate_limit() must set flags on matching lines."""

    def setUp(self):
        self.logger = logging.getLogger("test")
        self.logger.addHandler(logging.NullHandler())

    def _make_proc(self) -> ClaudeProcess:
        return ClaudeProcess(
            command="claude",
            rate_limit_patterns=CONFIG["rate_limit_patterns"],
            reset_time_pattern=CONFIG["reset_time_pattern"],
            buffer_seconds=300,
            logger=self.logger,
        )

    def test_rate_limit_pattern_detected(self):
        proc = self._make_proc()
        proc._check_rate_limit("Error: rate limit exceeded")
        self.assertTrue(proc.rate_limit_detected)

    def test_quota_exceeded_detected(self):
        proc = self._make_proc()
        proc._check_rate_limit("quota exceeded, please wait")
        self.assertTrue(proc.rate_limit_detected)

    def test_too_many_requests_detected(self):
        proc = self._make_proc()
        proc._check_rate_limit("429 too many requests")
        self.assertTrue(proc.rate_limit_detected)

    def test_normal_output_not_detected(self):
        proc = self._make_proc()
        proc._check_rate_limit("All tests passed.")
        self.assertFalse(proc.rate_limit_detected)

    def test_case_insensitive(self):
        proc = self._make_proc()
        proc._check_rate_limit("RATE LIMIT reached")
        self.assertTrue(proc.rate_limit_detected)

    def test_parses_wait_time_from_rate_limit_line(self):
        proc = self._make_proc()
        future_str = _make_future_time(delta_minutes=60)
        line = (
            f"You've hit your limit · resets {future_str} (Europe/Rome)"
        )
        proc._check_rate_limit(line)
        self.assertTrue(proc.rate_limit_detected)
        self.assertIsNotNone(proc.parsed_wait_seconds)
        # ~60 min + 300 s buffer ± 120 s tolerance
        self.assertAlmostEqual(proc.parsed_wait_seconds, 60 * 60 + 300, delta=120)


if __name__ == "__main__":
    unittest.main()
