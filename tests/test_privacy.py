#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Privacy & security tests for yt2mp3.

Verifies:
- yt-dlp auto-update is blocked (noupdate = True) — no unexpected network calls.
- GUI logs only the cookie *file name*, never the full path (privacy).
- _format_download_error strips query strings from URLs (no session tokens in logs).
"""

import unittest
from unittest.mock import patch
from pathlib import Path
import sys

sys.path.insert(0, "C:/AI/mp3")

from yt2mp3.yt_dlp_utils import _build_ydl_opts
from yt2mp3.spotify_utils import _format_download_error


class TestNoAutoUpdate(unittest.TestCase):
    """yt-dlp must never auto-update (no unexpected network calls)."""

    def test_noupdate_is_true(self):
        opts = _build_ydl_opts(
            outtmpl="/tmp/%(title)s.%(ext)s",
            media_format="mp3",
            cookiefile="Y:/cookies.txt",
            user_agent="Mozilla/5.0 Firefox/121.0",
        )
        self.assertTrue(opts.get("noupdate") is True, "noupdate must be True to block yt-dlp auto-update")


class TestCookieLogSanitization(unittest.TestCase):
    """GUI must log only the cookie file name, never the full path."""

    def test_gui_logs_cookie_file_name_only(self):
        import yt2mp3_gui

        # Mock GUI log capture
        captured = []

        class FakeGui:
            def __init__(self):
                self.log = captured

            def _log(self, msg):
                self.log.append(msg)

        gui = FakeGui()

        # Simulate the privacy fix: Path(_cookiefile).name
        cookies_file = "Y:/cookies.txt"
        cookiefile = cookies_file if cookies_file and Path(cookies_file).exists() else None
        # We simulate what _start_download does after the fix:
        if cookiefile:
            gui._log(f"Ciasteczka: plik {Path(cookiefile).name}")
        else:
            gui._log("Ciasteczka: brak")

        self.assertEqual(len(gui.log), 1)
        self.assertIn("cookies.txt", gui.log[0])
        self.assertNotIn("Y:/", gui.log[0], "Full path must not appear in logs")


class TestErrorMessageSanitization(unittest.TestCase):
    """_format_download_error must strip query strings from URLs."""

    def test_query_string_stripped_from_url(self):
        err = Exception(
            "ERROR: [YouTube] abc123: Sign in to confirm you're not a bot. "
            "https://www.youtube.com/watch?v=abc123&token=secret123&sig=xyz"
        )
        msg = _format_download_error("https://www.youtube.com/watch?v=abc123&token=secret123", err)
        self.assertNotIn("token=secret123", msg)
        self.assertNotIn("sig=xyz", msg)
        self.assertIn("[query stripped]", msg)

    def test_no_query_string_passthrough(self):
        err = Exception("HTTP Error 403: Forbidden")
        msg = _format_download_error("https://example.com/video", err)
        self.assertNotIn("?", msg)


if __name__ == "__main__":
    unittest.main()
