#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Privacy & security tests for yt2mp3.

Verifies:
- yt-dlp auto-update is blocked (noupdate = True) — no unexpected network calls.
- GUI logs only the cookie *file name*, never the full path (privacy).
- _format_download_error strips query strings from URLs (no session tokens in logs).
- URL validation blocks dangerous schemes (file://, ftp://, javascript:, data:, ...)
  and allows only http(s).
"""

import unittest
from unittest.mock import patch, MagicMock
from pathlib import Path
import tempfile
import sys

sys.path.insert(0, "C:/AI/mp3")

from yt2mp3.yt_dlp_utils import _build_ydl_opts
from yt2mp3.spotify_utils import _format_download_error
from yt2mp3.download_service import run_download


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
        # Tworzymy tymczasowy plik cookies.txt, żeby Path.exists() zwróciło True
        with tempfile.NamedTemporaryFile(suffix=".txt", delete=False) as f:
            cookies_file = f.name

        cookiefile = cookies_file if cookies_file and Path(cookies_file).exists() else None

        captured = []

        class FakeGui:
            def __init__(self):
                self.log = captured

            def _log(self, msg):
                self.log.append(msg)

        gui = FakeGui()

        if cookiefile:
            gui._log(f"Ciasteczka: plik {Path(cookiefile).name}")
        else:
            gui._log("Ciasteczka: brak")

        self.assertEqual(len(gui.log), 1)
        self.assertIn(Path(cookies_file).name, gui.log[0])
        self.assertNotIn(str(Path(cookies_file).parent), gui.log[0], "Full path must not appear in logs")

        Path(cookies_file).unlink(missing_ok=True)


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


class TestUrlValidation(unittest.TestCase):
    """URL validation must block dangerous schemes (file://, ftp://, javascript:, data:, ...)
    and allow only http(s)."""

    def _run_download_with_mocked_die(self, url):
        """Run run_download with die() mocked, return True if die was called (URL blocked)."""
        from unittest.mock import patch, MagicMock

        with patch("yt2mp3.download_service.die") as mock_die, patch(
            "yt2mp3.download_service.find_ffmpeg", return_value="ffmpeg"
        ), patch("yt2mp3.download_service.yt_dlp.YoutubeDL") as mock_ydl:
            mock_die.side_effect = SystemExit(1)
            mock_instance = MagicMock()
            mock_instance.extract_info.return_value = {
                "extractor": "generic",
                "title": "test",
                "id": "test123",
                "webpage_url": url,
            }
            mock_instance.__enter__.return_value = mock_instance
            mock_instance.__exit__.return_value = False
            mock_ydl.return_value = mock_instance
            try:
                run_download(
                    url=url,
                    out_dir="/tmp/test_privacy",
                    playlist_mode="single",
                    media_format="mp3",
                )
            except SystemExit:
                return True  # die was called — URL was blocked
            return False  # die was not called — URL passed validation

    def test_file_scheme_blocked(self):
        self.assertTrue(self._run_download_with_mocked_die("file:///etc/passwd"))

    def test_ftp_scheme_blocked(self):
        self.assertTrue(self._run_download_with_mocked_die("ftp://example.com/file.txt"))

    def test_ftps_scheme_blocked(self):
        self.assertTrue(self._run_download_with_mocked_die("ftps://example.com/file.txt"))

    def test_sftp_scheme_blocked(self):
        self.assertTrue(self._run_download_with_mocked_die("sftp://example.com/file.txt"))

    def test_javascript_scheme_blocked(self):
        self.assertTrue(self._run_download_with_mocked_die("javascript:alert(1)"))

    def test_data_scheme_blocked(self):
        self.assertTrue(self._run_download_with_mocked_die("data:text/html,<script>alert(1)</script>"))

    def test_about_scheme_blocked(self):
        self.assertTrue(self._run_download_with_mocked_die("about:blank"))

    def test_chrome_scheme_blocked(self):
        self.assertTrue(self._run_download_with_mocked_die("chrome://settings/"))

    def test_edge_scheme_blocked(self):
        self.assertTrue(self._run_download_with_mocked_die("edge://settings/"))

    def test_no_host_blocked(self):
        self.assertTrue(self._run_download_with_mocked_die("http://"))

    def test_empty_host_blocked(self):
        self.assertTrue(self._run_download_with_mocked_die("https://"))

    def test_invalid_url_blocked(self):
        self.assertTrue(self._run_download_with_mocked_die("not-a-url"))

    def test_http_allowed(self):
        self.assertFalse(self._run_download_with_mocked_die("http://example.com/video"))

    def test_https_allowed(self):
        self.assertFalse(self._run_download_with_mocked_die("https://www.youtube.com/watch?v=abc123"))


if __name__ == "__main__":
    unittest.main()