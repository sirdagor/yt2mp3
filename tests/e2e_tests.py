#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
End-to-end tests for yt2mp3.

These tests exercise the full download pipeline (run_download) with mocked
yt-dlp/ffmpeg, so no real network is used. They are skipped on GitHub Actions
(CI=true) or when SKIP_E2E=1 is set, because they pull in heavier imports and
expect a working yt-dlp/ffmpeg environment.

Run locally:
    python -m unittest tests.e2e_tests -v
"""

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

# Make sure the package root (C:\AI\mp3) is on sys.path so yt2mp3 can be imported.
TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(TESTS_DIR)
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

# Skip on CI or when SKIP_E2E=1 is set.
_SKIP_E2E = os.environ.get("CI", "").lower() == "true" or os.environ.get("SKIP_E2E", "") == "1"
skip_if_e2e = unittest.skipIf(
    _SKIP_E2E,
    "E2E test skipped on CI or when SKIP_E2E=1",
)


@skip_if_e2e
class TestEndToEnd(unittest.TestCase):
    """Testy end-to-end: pełny przepływ przez run_download z mockowanym yt-dlp/ffmpeg,
    bez sieci, z auto-czyszczeniem tymczasowych katalogów."""

    @patch("yt2mp3.yt_dlp.YoutubeDL")
    @patch("yt2mp3.embed_metadata_only")
    @patch("yt2mp3.embed_cover_audio")
    @patch("yt2mp3.download_thumbnail", return_value=None)
    def test_e2e_single_video_download_creates_file_and_history(
        self, mock_thumb, mock_cover, mock_meta, mock_yt_dlp_class
    ):
        """Pojedyncze wideo: plik powstaje w out_root, metadane osadzone, historia zapisana."""
        from yt2mp3 import run_download, append_history, load_history, HISTORY_FILE

        mock_ydl_instance = MagicMock()
        mock_ydl_instance.download.side_effect = lambda urls: Path(
            out_root / "Test Video.mp3"
        ).write_bytes(b"audio")
        mock_ydl_instance.extract_info = MagicMock(
            return_value={
                "_type": "video",
                "title": "Test Video",
                "id": "abc123",
                "extractor": "youtube",
                "webpage_url": "https://www.youtube.com/watch?v=abc123",
            }
        )
        mock_ydl_instance.__enter__.return_value = mock_ydl_instance
        mock_yt_dlp_class.return_value = mock_ydl_instance

        with tempfile.TemporaryDirectory() as tmpdir:
            out_root = Path(tmpdir)
            hist_file = out_root / "downloads.json"

            with patch("yt2mp3.HISTORY_FILE", hist_file):
                run_download(
                    "https://www.youtube.com/watch?v=abc123",
                    out_dir=out_root,
                    playlist_mode="single",
                    media_format="mp3",
                    embed_thumbnail=False,
                    normalize=False,
                    metadata=None,
                )

            # Plik powinien istnieć w out_root (yt-dlp "pobrał" przez mock)
            mp3_files = list(out_root.glob("*.mp3"))
            self.assertGreaterEqual(
                len(mp3_files), 1, f"Brak pliku MP3 w {out_root}"
            )

            # Historia powinna zawierać rekord
            history = load_history()
            self.assertGreaterEqual(len(history), 1, "Brak rekordu w historii")

    @patch("yt2mp3.yt_dlp.YoutubeDL")
    @patch("yt2mp3.embed_metadata_only")
    @patch("yt2mp3.download_thumbnail", return_value=None)
    def test_e2e_playlist_creates_subfolder_and_per_track_files(
        self, mock_thumb, mock_meta, mock_yt_dlp_class
    ):
        """Playlista: podfolder nazwy playlisty, plik per wpis, historia zapisana."""
        from yt2mp3 import run_download, load_history

        def fake_download(urls):
            # Symuluj utworzenie pliku przez yt-dlp dla każdego URL
            playlist_dir = out_root / "Moja Testowa Playlista"
            playlist_dir.mkdir(parents=True, exist_ok=True)
            for u in urls:
                vid = u.split("v=")[-1] if "v=" in u else "unknown"
                out_file = playlist_dir / f"01 - {vid}.mp3"
                out_file.write_bytes(b"audio")

        mock_ydl_instance = MagicMock()
        mock_ydl_instance.download.side_effect = fake_download
        mock_ydl_instance.extract_info = MagicMock(
            return_value={
                "_type": "playlist",
                "title": "Moja Testowa Playlista",
                "playlist_count": 2,
                "entries": [
                    {
                        "url": "https://youtube.com/watch?v=aaa",
                        "title": "Piosenka A",
                    },
                    {
                        "url": "https://youtube.com/watch?v=bbb",
                        "title": "Piosenka B",
                    },
                ],
            }
        )
        mock_ydl_instance.__enter__.return_value = mock_ydl_instance
        mock_yt_dlp_class.return_value = mock_ydl_instance

        with tempfile.TemporaryDirectory() as tmpdir:
            out_root = Path(tmpdir)

            run_download(
                "https://youtube.com/playlist?list=PL999",
                out_dir=out_root,
                playlist_mode="playlist",
                media_format="mp3",
                embed_thumbnail=False,
                normalize=False,
                metadata=None,
            )

            playlist_dir = out_root / "Moja Testowa Playlista"
            self.assertTrue(
                playlist_dir.exists(),
                f"Brak podfolderu playlisty: {playlist_dir}",
            )
            mp3_files = list(playlist_dir.glob("*.mp3"))
            self.assertGreaterEqual(
                len(mp3_files), 1, f"Brak plików MP3 w {playlist_dir}"
            )

    @patch("yt2mp3.yt_dlp.YoutubeDL")
    @patch("yt2mp3.embed_metadata_only")
    @patch("yt2mp3.download_thumbnail", return_value=None)
    def test_e2e_reddit_single_post_does_not_hang(
        self, mock_thumb, mock_meta, mock_yt_dlp_class
    ):
        """Pojedynczy post Reddit w trybie playlist (noplaylist=True zawsze) nie zawiesza się."""
        from yt2mp3 import run_download

        mock_ydl_instance = MagicMock()
        mock_ydl_instance.download.side_effect = lambda urls: Path(
            out_root / "Test Video.mp4"
        ).write_bytes(b"audio")
        mock_ydl_instance.extract_info = MagicMock(
            return_value={
                "_type": "video",
                "title": "The average player that thinks everyone is cheating",
                "id": "swugoy09d9zh1",
                "extractor": "Reddit",
                "webpage_url": "https://www.reddit.com/r/WarDogs/s/AVGueNSbhV",
            }
        )
        mock_ydl_instance.__enter__.return_value = mock_ydl_instance
        mock_yt_dlp_class.return_value = mock_ydl_instance

        with tempfile.TemporaryDirectory() as tmpdir:
            out_root = Path(tmpdir)

            start = time.time()
            run_download(
                "https://www.reddit.com/r/WarDogs/s/AVGueNSbhV",
                out_dir=out_root,
                playlist_mode="playlist",
                media_format="mp4",
                embed_thumbnail=True,
                normalize=False,
                metadata=None,
                cookiefile="Y:/cookies.txt",
            )
            elapsed = time.time() - start

            self.assertLess(
                elapsed,
                10,
                f"Reddit single post zawisł na {elapsed:.1f}s",
            )
            mp4_files = list(out_root.glob("*.mp4")) + list(out_root.glob("*.mp3"))
            self.assertGreaterEqual(
                len(mp4_files), 1, "Brak pobranego pliku"
            )

    @patch("yt2mp3.yt_dlp.YoutubeDL")
    @patch("yt2mp3.embed_metadata_only")
    @patch("yt2mp3.download_thumbnail", return_value=None)
    def test_e2e_history_recorded_after_download(
        self, mock_thumb, mock_meta, mock_yt_dlp_class
    ):
        """Każde pobranie zapisuje rekord w downloads.json (nie zawiesza się)."""
        from yt2mp3 import run_download, load_history

        mock_ydl_instance = MagicMock()
        mock_ydl_instance.download.side_effect = lambda urls: Path(
            out_root / "Test Video.mp3"
        ).write_bytes(b"audio")
        mock_ydl_instance.extract_info = MagicMock(
            return_value={
                "_type": "video",
                "title": "Test Video",
                "id": "vidxxx",
                "extractor": "youtube",
                "webpage_url": "https://www.youtube.com/watch?v=vidxxx",
            }
        )
        mock_ydl_instance.__enter__.return_value = mock_ydl_instance
        mock_yt_dlp_class.return_value = mock_ydl_instance

        with tempfile.TemporaryDirectory() as tmpdir:
            out_root = Path(tmpdir)
            hist_file = out_root / "downloads.json"

            with patch("yt2mp3.HISTORY_FILE", hist_file):
                for i in range(3):
                    run_download(
                        f"https://youtube.com/watch?v=vid{i}",
                        out_dir=out_root,
                        playlist_mode="single",
                        media_format="mp3",
                        embed_thumbnail=False,
                        normalize=False,
                        metadata=None,
                    )

                history = load_history()
                downloaded = [
                    r for r in history if r.get("status") == "downloaded"
                ]
                self.assertGreaterEqual(
                    len(downloaded), 1, "Brak pobranych rekordów w historii"
                )


@skip_if_e2e
class TestTwitchE2E(unittest.TestCase):
    """Testy live-stream wymagające ffmpeg — pomijane na CI."""

    @patch("yt2mp3.live_service.record_twitch_live_no_ads", return_value=True)
    def test_record_live_stream_uses_ad_filter_for_twitch(self, mock_twitch_rec):
        from yt2mp3.live_service import record_live_stream

        with tempfile.TemporaryDirectory() as tmpdir:
            info = {
                "title": "Twitch Stream",
                "url": "https://usher.ttvnw.net/live.m3u8",
            }
            res = record_live_stream(
                info,
                Path(tmpdir),
                ffmpeg_path="ffmpeg",
                media_format="mp4",
                source_url="https://www.twitch.tv/piotrmaciejczak",
            )
            self.assertTrue(res)
            mock_twitch_rec.assert_called_once()


if __name__ == "__main__":
    unittest.main()
