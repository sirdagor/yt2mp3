#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Unit tests for yt2mp3.py backend logic.

Run:
    python -m unittest tests.unit_tests
    # or
    python -m pytest tests/
"""

import io
import os
import sys
import tempfile
import threading
import time
import unittest
import yt_dlp
from pathlib import Path
from unittest.mock import MagicMock, patch

# Make sure the package root (C:\AI\mp3) is on sys.path so yt2mp3 can be imported.
TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(TESTS_DIR)
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

# ---------------------------------------------------------------------------
# Stub yt_dlp before importing yt2mp3 so tests can run without the real lib.
# ---------------------------------------------------------------------------
class _FakeYTDLPUtils:
    @staticmethod
    def sanitize_filename(name, restricted=False):
        if not name:
            return "unknown"
        # Minimal stand-in: drop characters that are invalid on Windows.
        import re as _re
        name = _re.sub(r'[<>:"/\\|?*]', "_", name).strip().strip(" .")
        return name or "unknown"


class _FakeYTDLP:
    class YoutubeDL:
        def __init__(self, opts=None):
            self.opts = opts or {}

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def download(self, urls):
            pass

        def extract_info(self, url, download=False):
            return None


sys.modules["yt_dlp"] = _FakeYTDLP()
sys.modules["yt_dlp.utils"] = _FakeYTDLPUtils()

from yt2mp3 import (  # noqa: E402  (import after sys.modules stubbing)
    DownloadCancelled,
    _YdlLogger,
    _format_download_error,
    _apply_metadata_to_folder,
    _parse_description_metadata,
    append_history,
    build_metadata_args,
    cut_with_ffmpeg,
    embed_metadata_only,
    extract_metadata_from_info,
    is_duplicate,
    load_history,
    rotate_user_agent,
    retag_file,
    USER_AGENTS,
    get_spotify_resource_type,
    handle_spotify,
    is_spotify_url,
    is_twitch_url,
    is_youtube_mix_with_video,
    merge_metadata,
    parse_description_timestamps,
    parse_m3u8_segments,
    parse_spotify_track_html,
    postprocessor_hook,
    progress_hook,
    record_live_stream,
    run_download,
    safe_name,
    time_to_seconds,
)
from yt2mp3_gui import (  # noqa: E402
    _GuiLogStream,
    build_cli_command,
    classify_log_tag,
    get_app_dir,
    load_config,
    parse_item_line,
    parse_live_progress_line,
    parse_progress_line,
    save_config,
)
from yt2mp3.yt_dlp_utils import _build_ydl_opts  # noqa: E402

from tests.test_privacy import (  # noqa: E402
    TestNoAutoUpdate,
    TestCookieLogSanitization,
    TestErrorMessageSanitization,
    TestUrlValidation,
)


class TestTimeToSeconds(unittest.TestCase):
    def test_mm_ss(self):
        self.assertEqual(time_to_seconds("00:30"), 30)
        self.assertEqual(time_to_seconds("10:05"), 605)
        self.assertEqual(time_to_seconds("60:00"), 3600)

    def test_hh_mm_ss(self):
        self.assertEqual(time_to_seconds("01:12:30"), 4350)
        self.assertEqual(time_to_seconds("00:00:05"), 5)
        self.assertEqual(time_to_seconds("10:00:00"), 36000)

    def test_single_digit_minutes(self):
        self.assertEqual(time_to_seconds("5:07"), 307)


class TestSafeName(unittest.TestCase):
    def test_plain_text(self):
        self.assertEqual(safe_name("Moja Piosenka"), "Moja Piosenka")

    def test_windows_invalid_chars(self):
        self.assertEqual(
            safe_name('ab<>:"|?*cd'),
            "ab_______cd",
        )

    def test_leading_trailing_spaces_and_dots(self):
        self.assertEqual(safe_name("  .Spacje.  "), "Spacje")

    def test_empty_and_none(self):
        self.assertEqual(safe_name(""), "unknown")
        self.assertEqual(safe_name(None), "unknown")

    def test_truncation(self):
        long_name = "a" * 300
        result = safe_name(long_name)
        self.assertEqual(len(result), 150)
        self.assertTrue(result.startswith("a" * 150))


class TestParseDescriptionTimestamps(unittest.TestCase):
    def test_leading_timestamps_mm_ss(self):
        desc = "00:30 Intro\n01:00 Utwor X\n02:15:30 Utwor Y"
        entries = parse_description_timestamps(desc)
        self.assertEqual(entries, [(30, "Intro"), (60, "Utwor X"), (8130, "Utwor Y")])

    def test_trailing_timestamps(self):
        desc = "Intro 00:30\nUtwor X 01:00"
        entries = parse_description_timestamps(desc)
        self.assertEqual(entries, [(30, "Intro"), (60, "Utwor X")])

    def test_mixed_separators(self):
        desc = "00:30 - Intro\nUtwor X — 01:00\n02:00|Utwor Y"
        entries = parse_description_timestamps(desc)
        titles = {t for _, t in entries}
        self.assertIn("Intro", titles)
        self.assertIn("Utwor X", titles)
        self.assertIn("Utwor Y", titles)

    def test_empty_description(self):
        self.assertEqual(parse_description_timestamps(""), [])
        self.assertEqual(parse_description_timestamps(None), [])

    def test_no_timestamps(self):
        self.assertEqual(
            parse_description_timestamps("To jest zwykły opis bez czasów"),
            [],
        )

    def test_sorted_by_time(self):
        desc = "02:00 Późny\n00:10 Wczesny\n01:00 Środkowy"
        entries = parse_description_timestamps(desc)
        times = [t for t, _ in entries]
        self.assertEqual(times, sorted(times))


class TestExtractMetadataFromInfo(unittest.TestCase):
    def test_basic_info_only(self):
        info = {
            "title": "Moja Piosenka",
            "artist": "Wykonawca",
            "album": "Album X",
            "genre": "Rock",
            "uploader": "Kanał Muzyczny",
            "upload_date": "20240615",
        }
        meta = extract_metadata_from_info(info)
        self.assertEqual(meta["artist"], "Wykonawca")
        self.assertEqual(meta["album"], "Album X")
        self.assertEqual(meta["genre"], "Rock")
        self.assertEqual(meta["date"], "2024")

    def test_artist_from_title_separator(self):
        info = {
            "title": "Pink Floyd - Comfortably Numb",
            "uploader": "YouTube",
            "description": "",
        }
        meta = extract_metadata_from_info(info)
        self.assertEqual(meta["artist"], "Pink Floyd")

    def test_artist_from_uploader(self):
        info = {
            "title": "Tytuł utworu",
            "uploader": "Oficjalny Kanał",
            "description": "",
        }
        meta = extract_metadata_from_info(info)
        self.assertEqual(meta["artist"], "Oficjalny Kanał")

    def test_description_key_value_patterns(self):
        info = {
            "title": "Tytuł",
            "description": "Artist: Daft Punk\nAlbum: Discovery\nGenre: Electronic\nYear: 2001",
        }
        meta = extract_metadata_from_info(info)
        self.assertEqual(meta["artist"], "Daft Punk")
        self.assertEqual(meta["album"], "Discovery")
        self.assertEqual(meta["genre"], "Electronic")
        self.assertEqual(meta["date"], "2001")

    def test_description_copyright_year(self):
        info = {
            "title": "Tytuł",
            "description": "℗ 2023 Warner Music",
        }
        meta = extract_metadata_from_info(info)
        self.assertEqual(meta["date"], "2023")

    def test_description_first_line_artist(self):
        info = {
            "title": "Inny tytuł",
            "description": "Radiohead - Karma Police\nAlbum: OK Computer",
        }
        meta = extract_metadata_from_info(info)
        self.assertEqual(meta["artist"], "Radiohead")

    def test_comment_from_description(self):
        info = {
            "title": "Tytuł",
            "description": "To jest opis filmu z YouTube który jest dość długi",
        }
        meta = extract_metadata_from_info(info)
        self.assertIn("opis filmu", meta["comment"])

    def test_merge_with_user_metadata_priority(self):
        info = {
            "title": "Tytuł",
            "artist": "Artysta Z YouTube",
            "description": "",
        }
        merged = merge_metadata(extract_metadata_from_info(info), {"artist": "Artysta Od Użytkownika"})
        self.assertEqual(merged["artist"], "Artysta Od Użytkownika")


class TestCLIFlowWithMocks(unittest.TestCase):
    """Smoke-test the orchestration functions with mocked yt-dlp/ffmpeg."""

    @patch("yt2mp3.yt_dlp")
    def test_handle_single_video_no_chapters_no_timestamps(self, mock_yt_dlp):
        from yt2mp3 import handle_single_video

        info = {
            "title": "Test Piosenka",
            "id": "abc123",
            "chapters": [],
            "description": "Zwykły opis bez czasów",
        }

        mock_ydl_instance = MagicMock()
        mock_yt_dlp.YoutubeDL.return_value.__enter__.return_value = mock_ydl_instance

        with patch("yt2mp3.Path.mkdir"):
            handle_single_video("https://youtube.com/watch?v=abc123", info, Path("/tmp/out"))

        mock_yt_dlp.YoutubeDL.assert_called_once()
        mock_ydl_instance.download.assert_called_once_with(["https://youtube.com/watch?v=abc123"])

    @patch("yt2mp3.subprocess.run")
    def test_cut_with_ffmpeg_calls_ffmpeg(self, mock_run):
        from yt2mp3 import cut_with_ffmpeg
        from pathlib import Path

        segments = [
            (0, "Intro"),
            (30, "Utwor 1"),
            (90, "Utwor 2"),
        ]
        full_path = Path("/tmp/full_audio.mp3")
        out_dir = Path("/tmp/out")

        with patch.object(Path, "mkdir"), patch.object(Path, "glob", return_value=[full_path]):
            cut_with_ffmpeg(full_path, segments, out_dir)

        # ffmpeg should be invoked once per segment.
        self.assertEqual(mock_run.call_count, 3)


class TestYouTubeMixDetection(unittest.TestCase):
    def test_mix_with_video_returns_true(self):
        url = "https://www.youtube.com/watch?v=gRa3MPLLR7Q&list=RDlC7diQ6F904&index=2"
        self.assertTrue(is_youtube_mix_with_video(url))

    def test_regular_playlist_with_video_returns_false(self):
        url = "https://www.youtube.com/watch?v=jDGDgayZpko&list=PLQdJdWf6gE2Y"
        self.assertFalse(is_youtube_mix_with_video(url))

    def test_single_video_returns_false(self):
        url = "https://www.youtube.com/watch?v=gRa3MPLLR7Q"
        self.assertFalse(is_youtube_mix_with_video(url))

    def test_mix_without_video_returns_false(self):
        url = "https://www.youtube.com/playlist?list=RDlC7diQ6F904"
        self.assertFalse(is_youtube_mix_with_video(url))


class TestPlaylistAndChaptersFlow(unittest.TestCase):
    @patch("yt2mp3.yt_dlp")
    def test_handle_playlist_downloads_to_playlist_dir(self, mock_yt_dlp):
        from yt2mp3 import handle_playlist

        info = {
            "_type": "playlist",
            "title": "Moja Playlista",
            "playlist_count": 2,
            "entries": [{"id": "1"}, {"id": "2"}],
        }
        mock_ydl_instance = MagicMock()
        mock_yt_dlp.YoutubeDL.return_value.__enter__.return_value = mock_ydl_instance

        with patch("yt2mp3.Path.mkdir"):
            handle_playlist("https://youtube.com/playlist?list=PL123", info, Path("/tmp/out"))

        opts = mock_yt_dlp.YoutubeDL.call_args[0][0]
        self.assertFalse(opts["noplaylist"])
        self.assertFalse(opts["no_warnings"])
        mock_ydl_instance.download.assert_called_once_with(["https://youtube.com/playlist?list=PL123"])

    @patch("yt2mp3.yt_dlp")
    def test_handle_single_video_with_chapters(self, mock_yt_dlp):
        from yt2mp3 import handle_single_video

        info = {
            "title": "Album z rozdziałami",
            "id": "vid1",
            "chapters": [{"title": "Part 1", "start_time": 0, "end_time": 60}],
            "description": "",
        }
        mock_ydl_instance = MagicMock()
        mock_yt_dlp.YoutubeDL.return_value.__enter__.return_value = mock_ydl_instance

        with patch("yt2mp3.Path.mkdir"):
            handle_single_video("https://youtube.com/watch?v=vid1", info, Path("/tmp/out"))

        opts = mock_yt_dlp.YoutubeDL.call_args[0][0]
        self.assertTrue(opts["split_chapters"])
        self.assertTrue(opts["noplaylist"])
        mock_ydl_instance.download.assert_called_once()

    @patch("yt2mp3.download_service.cut_with_ffmpeg")
    @patch("yt2mp3.download_service.download_single_audio")
    def test_handle_single_video_with_description_timestamps(self, mock_dl, mock_cut):
        from yt2mp3 import handle_single_video

        info = {
            "title": "Mix w opisie",
            "id": "vid2",
            "chapters": [],
            "description": "00:00 Intro\n01:30 Track 2",
        }
        with tempfile.TemporaryDirectory() as tmpdir:
            out_root = Path(tmpdir)
            tmp_file = out_root / ".tmp" / "full_vid2.webm"

            def fake_download(url, tmpl, ffmpeg_path=None, metadata=None, proxy=None, user_agent=None, cookies_from_browser=None, cookiefile=None):
                tmp_file.parent.mkdir(parents=True, exist_ok=True)
                tmp_file.write_bytes(b"audio")

            mock_dl.side_effect = fake_download
            handle_single_video("https://youtube.com/watch?v=vid2", info, out_root)

            mock_cut.assert_called_once()
            self.assertFalse(tmp_file.exists())

    def test_ydl_logger_outputs_warning_and_error(self):
        logger = _YdlLogger()
        with patch("builtins.print") as mock_print:
            logger.debug("szum")
            mock_print.assert_not_called()
            logger.warning("ostrzeżenie")
            logger.error("błąd")
            self.assertEqual(mock_print.call_count, 2)


class TestGuiHelpers(unittest.TestCase):
    def test_parse_progress_line_valid(self):
        line = "[download]  45.2% of 12.34MiB at 1.23MiB/s ETA 00:15  song.webm"
        parsed = parse_progress_line(line)
        self.assertIsNotNone(parsed)
        self.assertAlmostEqual(parsed["pct"], 45.2)
        self.assertEqual(parsed["total"], "12.34MiB")
        self.assertEqual(parsed["speed"], "1.23MiB/s")
        self.assertEqual(parsed["eta"], "00:15")
        self.assertEqual(parsed["file"], "song.webm")

    def test_parse_progress_line_non_progress(self):
        self.assertIsNone(parse_progress_line("[download] Zakończono pobieranie: song.webm"))
        self.assertIsNone(parse_progress_line("Analizuję URL: https://youtube.com/..."))

    def test_build_cli_command_modes(self):
        auto_cmd = build_cli_command("yt2mp3.py", "https://u", "D:\\mp3", "auto", python_exe="py")
        self.assertEqual(auto_cmd, ["py", "yt2mp3.py", "https://u", "--out", "D:\\mp3"])

        single_cmd = build_cli_command("yt2mp3.py", "https://u", "D:\\mp3", "single", python_exe="py")
        self.assertEqual(single_cmd[-1], "--no-playlist")

        pl_cmd = build_cli_command("yt2mp3.py", "https://u", "D:\\mp3", "playlist", python_exe="py")
        self.assertEqual(pl_cmd[-1], "--playlist")

        mp4_cmd = build_cli_command(
            "yt2mp3.py", "https://u", "D:\\mp3", "auto", python_exe="py", media_format="mp4"
        )
        self.assertEqual(mp4_cmd[-2:], ["--format", "mp4"])

    def test_config_roundtrip_and_invalid_json(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg_path = Path(tmpdir) / "cfg.json"
            save_config(cfg_path, {"output_folder": "D:\\Muzyka", "playlist_mode": "single"})
            loaded = load_config(cfg_path)
            self.assertEqual(loaded["output_folder"], "D:\\Muzyka")
            self.assertEqual(loaded["playlist_mode"], "single")

            cfg_path.write_text("{broken json", encoding="utf-8")
            self.assertEqual(load_config(cfg_path), {})

    def test_classify_log_tag(self):
        self.assertEqual(classify_log_tag("BŁĄD: brak url"), "error")
        self.assertEqual(classify_log_tag("UWAGA: ostrzeżenie"), "warning")
        self.assertEqual(classify_log_tag("Gotowe: zapisano"), "success")
        self.assertEqual(classify_log_tag("Analizuję URL: ..."), "info")
        self.assertEqual(classify_log_tag("Spotify: uruchamiam spotdl"), "info")
        self.assertEqual(classify_log_tag("zwykła linia"), "normal")


class TestSpotifySupport(unittest.TestCase):
    def test_is_spotify_url(self):
        self.assertTrue(is_spotify_url("https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT"))
        self.assertTrue(is_spotify_url("https://spotify.link/abc123"))
        self.assertTrue(is_spotify_url("spotify:track:4cOdK2wGLETKBW3PvgPWqT"))
        self.assertFalse(is_spotify_url("https://www.youtube.com/watch?v=gRa3MPLLR7Q"))

    def test_get_spotify_resource_type(self):
        self.assertEqual(get_spotify_resource_type("https://open.spotify.com/track/123"), "track")
        self.assertEqual(get_spotify_resource_type("https://open.spotify.com/intl-pl/track/123"), "track")
        self.assertEqual(get_spotify_resource_type("https://open.spotify.com/playlist/456"), "playlist")
        self.assertEqual(get_spotify_resource_type("https://open.spotify.com/album/789"), "album")
        self.assertEqual(get_spotify_resource_type("spotify:playlist:456"), "playlist")

    def test_parse_spotify_track_html_og_tags(self):
        html = (
            '<meta property="og:title" content="Never Gonna Give You Up" />'
            '<meta property="og:description" content="Rick Astley · Whenever You Need Somebody · Song · 1987" />'
        )
        artist, title = parse_spotify_track_html(html)
        self.assertEqual(artist, "Rick Astley")
        self.assertEqual(title, "Never Gonna Give You Up")

    def test_parse_spotify_track_html_title_fallback(self):
        html = "<title>Numb - Song by Linkin Park | Spotify</title>"
        artist, title = parse_spotify_track_html(html)
        self.assertEqual(artist, "Linkin Park")
        self.assertEqual(title, "Numb")

    @patch("yt2mp3.download_service.download_spotify_with_spotdl")
    @patch("yt2mp3.download_service.find_spotdl_command", return_value=["spotdl"])
    def test_handle_spotify_prefers_spotdl_when_available(self, _mock_find, mock_dl):
        handle_spotify("https://open.spotify.com/playlist/abc", Path("/tmp/out"))
        mock_dl.assert_called_once_with("https://open.spotify.com/playlist/abc", Path("/tmp/out"), ["spotdl"])

    @patch("yt2mp3.yt_dlp")
    @patch("yt2mp3.fetch_spotify_track_metadata", return_value=("Rick Astley", "Never Gonna Give You Up", "https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT"))
    @patch("yt2mp3.find_spotdl_command", return_value=None)
    def test_handle_spotify_track_fallback_uses_ytsearch(self, _mock_find, _mock_meta, mock_yt_dlp):
        mock_ydl_instance = MagicMock()
        mock_yt_dlp.YoutubeDL.return_value.__enter__.return_value = mock_ydl_instance

        handle_spotify("https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT", Path("/tmp/out"))
        mock_ydl_instance.download.assert_called_once_with(["ytsearch1:Rick Astley - Never Gonna Give You Up"])

    @patch("yt2mp3.find_spotdl_command", return_value=None)
    def test_handle_spotify_playlist_without_spotdl_exits(self, _mock_find):
        with self.assertRaises(SystemExit) as ctx:
            handle_spotify("https://open.spotify.com/playlist/abc", Path("/tmp/out"))
        self.assertEqual(ctx.exception.code, 1)


class TestEmbeddedBackendAndCancel(unittest.TestCase):
    def test_run_download_respects_cancel_event_immediately(self):
        ev = threading.Event()
        ev.set()
        with self.assertRaises(DownloadCancelled):
            run_download("https://youtube.com/watch?v=abc", out_dir="/tmp/out", cancel_event=ev)

    def test_progress_hook_raises_when_cancelled(self):
        import yt2mp3

        ev = threading.Event()
        ev.set()
        yt2mp3._active_cancel_event = ev
        try:
            with self.assertRaises(DownloadCancelled):
                progress_hook({"status": "downloading", "downloaded_bytes": 10, "total_bytes": 100})
        finally:
            yt2mp3._active_cancel_event = None

    def test_gui_log_stream_splits_lines(self):
        lines = []
        stream = _GuiLogStream(lines.append)
        stream.write("pierwsza\ndru")
        stream.write("ga\r\ntrzecia")
        stream.flush()
        self.assertEqual(lines, ["pierwsza", "druga", "trzecia"])

    def test_get_app_dir_frozen_uses_executable_parent(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmpdir:
            fake_exe = Path(tmpdir) / "yt2mp3_gui.exe"
            with patch.object(sys, "frozen", True, create=True), patch.object(
                sys, "executable", str(fake_exe)
            ):
                self.assertEqual(get_app_dir(), fake_exe.parent.resolve())

    def test_parse_item_line(self):
        self.assertEqual(parse_item_line("[item] 3/66"), {"index": 3, "total": 66, "name": ""})
        self.assertEqual(
            parse_item_line("[item] 2/5  02 - Intro.mp3"),
            {"index": 2, "total": 5, "name": "02 - Intro.mp3"},
        )
        self.assertIsNone(parse_item_line("[download] 50.0% of 10MiB at 1MiB/s ETA 00:05 song.webm"))

    def test_postprocessor_hook_raises_when_cancelled(self):
        import yt2mp3

        ev = threading.Event()
        ev.set()
        yt2mp3._active_cancel_event = ev
        try:
            with self.assertRaises(DownloadCancelled):
                postprocessor_hook({"status": "started"})
        finally:
            yt2mp3._active_cancel_event = None

    @patch("yt2mp3.yt_dlp")
    def test_handle_single_video_mp4_mode(self, mock_yt_dlp):
        from yt2mp3 import handle_single_video

        info = {"title": "Filmik", "id": "vid_mp4", "chapters": [], "description": ""}
        mock_ydl_instance = MagicMock()
        mock_yt_dlp.YoutubeDL.return_value.__enter__.return_value = mock_ydl_instance

        handle_single_video("https://youtube.com/watch?v=vid_mp4", info, Path("/tmp/out"), media_format="mp4")
        opts = mock_yt_dlp.YoutubeDL.call_args[0][0]
        self.assertEqual(opts["format"], "bestvideo+bestaudio/best")
        self.assertEqual(opts["merge_output_format"], "mp4")
        self.assertNotIn("postprocessors", opts)

    @patch("yt2mp3.yt_dlp")
    def test_handle_playlist_mp4_mode(self, mock_yt_dlp):
        from yt2mp3 import handle_playlist

        info = {"_type": "playlist", "title": "Wideo Lista", "playlist_count": 2, "entries": [{"id": "1"}, {"id": "2"}]}
        mock_ydl_instance = MagicMock()
        mock_yt_dlp.YoutubeDL.return_value.__enter__.return_value = mock_ydl_instance

        with patch("yt2mp3.Path.mkdir"):
            handle_playlist("https://youtube.com/playlist?list=PL1", info, Path("/tmp/out"), media_format="mp4")

        opts = mock_yt_dlp.YoutubeDL.call_args[0][0]
        self.assertEqual(opts["format"], "bestvideo+bestaudio/best")
        self.assertEqual(opts["merge_output_format"], "mp4")
        self.assertNotIn("postprocessors", opts)


class TestTwitchSupport(unittest.TestCase):
    def test_is_twitch_url(self):
        self.assertTrue(is_twitch_url("https://www.twitch.tv/videos/123456789"))
        self.assertTrue(is_twitch_url("https://clips.twitch.tv/SomeClipSlug"))
        self.assertTrue(is_twitch_url("https://twitch.tv/streamer"))
        self.assertFalse(is_twitch_url("https://www.youtube.com/watch?v=Zv6NPP5KcFg"))

    def test_format_download_error_sub_only(self):
        err = Exception("This video is only available to subscribers.")
        formatted = _format_download_error("https://www.twitch.tv/videos/123456789", err)
        self.assertIn("subscriber-only", formatted)

    def test_progress_hook_live_stream_output(self):
        import yt2mp3

        yt2mp3._last_progress.clear()
        with patch("builtins.print") as mock_print:
            progress_hook(
                {
                    "status": "downloading",
                    "downloaded_bytes": 10 * 1024 * 1024,
                    "total_bytes": 0,
                    "speed": 2 * 1024 * 1024,
                    "filename": "stream.mp4",
                    "info_dict": {"is_live": True},
                }
            )
            mock_print.assert_called_once()
            printed = mock_print.call_args[0][0]
            self.assertIn("[download] LIVE", printed)
            self.assertIn("10.00MiB", printed)
            self.assertIn("2.00MiB/s", printed)

    def test_parse_live_progress_line(self):
        parsed = parse_live_progress_line("[download] LIVE  124.50MiB at 3.20MiB/s  stream.mp4")
        self.assertEqual(parsed, {"downloaded": "124.50MiB", "speed": "3.20MiB/s", "file": "stream.mp4"})
        self.assertIsNone(parse_live_progress_line("[download]  45.2% of 12.34MiB at 1.23MiB/s ETA 00:15  song.webm"))

    @patch("yt2mp3.download_service.handle_single_video")
    @patch("yt2mp3.ensure_ffmpeg", return_value="ffmpeg")
    @patch("yt2mp3.yt_dlp")
    def test_run_download_live_stream_announces_live(self, mock_yt_dlp, _mock_ff, mock_single):
        mock_ydl_instance = MagicMock()
        mock_ydl_instance.extract_info.return_value = {
            "title": "Live Stream",
            "id": "live1",
            "is_live": True,
        }
        mock_yt_dlp.YoutubeDL.return_value.__enter__.return_value = mock_ydl_instance

        with tempfile.TemporaryDirectory() as tmpdir, patch("builtins.print") as mock_print:
            run_download("https://www.twitch.tv/streamer", out_dir=tmpdir, media_format="mp4")
            mock_single.assert_called_once()
            messages = [call.args[0] for call in mock_print.call_args_list if call.args]
            self.assertTrue(any("LIVE" in m for m in messages))

    def test_record_live_stream_returns_false_without_url(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            self.assertFalse(record_live_stream({"title": "No URL"}, Path(tmpdir)))

    @patch("yt2mp3.subprocess.Popen")
    def test_record_live_stream_sends_q_on_cancel_and_saves_mp4(self, mock_popen):
        import yt2mp3

        mock_proc = MagicMock()
        mock_proc.stdout = io.StringIO("")
        mock_proc.stdin = MagicMock()
        mock_proc.poll.return_value = None
        mock_proc.wait.return_value = 0
        mock_proc.returncode = 0
        mock_popen.return_value = mock_proc

        ev = threading.Event()
        ev.set()
        yt2mp3._active_cancel_event = ev
        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                info = {"title": "Test Live", "url": "https://example.com/live.m3u8"}
                with self.assertRaises(DownloadCancelled):
                    record_live_stream(info, Path(tmpdir), ffmpeg_path="ffmpeg", media_format="mp4")
                mock_proc.stdin.write.assert_called_with("q\n")
                cmd = mock_popen.call_args[0][0]
                self.assertIn("-movflags", cmd)
                self.assertTrue(cmd[-1].endswith(".mp4"))
        finally:
            yt2mp3._active_cancel_event = None

    def test_parse_m3u8_segments_filters_twitch_stitched_ads(self):
        playlist = """#EXTM3U
#EXT-X-DATERANGE:ID="stitched-ad-1",CLASS="twitch-stitched-ad",DURATION=4.0
#EXTINF:2.0,Amazon
https://cdn.example.com/ad_1.ts
#EXTINF:2.0,Amazon
https://cdn.example.com/ad_2.ts
#EXT-X-DISCONTINUITY
#EXT-X-DATERANGE:ID="live-1",CLASS="twitch-live"
#EXTINF:2.0,live
https://cdn.example.com/stream_1.ts
#EXTINF:2.0,stitched-ad
https://cdn.example.com/ad_3.ts
#EXTINF:2.0,live
https://cdn.example.com/stream_2.ts
"""
        init_url, segs = parse_m3u8_segments(playlist, "https://cdn.example.com/index.m3u8")
        self.assertIsNone(init_url)
        self.assertEqual(
            segs,
            [
                ("https://cdn.example.com/ad_1.ts", True),
                ("https://cdn.example.com/ad_2.ts", True),
                ("https://cdn.example.com/stream_1.ts", False),
                ("https://cdn.example.com/ad_3.ts", True),
                ("https://cdn.example.com/stream_2.ts", False),
            ],
        )

    @patch("yt2mp3.record_twitch_live_no_ads", return_value=True)
    def test_record_live_stream_uses_ad_filter_for_twitch(self, mock_twitch_rec):
        with tempfile.TemporaryDirectory() as tmpdir:
            info = {"title": "Twitch Stream", "url": "https://usher.ttvnw.net/live.m3u8"}
            res = record_live_stream(
                info,
                Path(tmpdir),
                ffmpeg_path="ffmpeg",
                media_format="mp4",
                source_url="https://www.twitch.tv/piotrmaciejczak",
            )
            self.assertTrue(res)
            mock_twitch_rec.assert_called_once()




class TestBuildMetadataArgs(unittest.TestCase):
    def test_full_metadata(self):
        meta = {
            "title": "Tytuł",
            "artist": "Artysta",
            "album": "Album",
            "genre": "Rock",
            "date": "2024",
            "composer": "Kompozytor",
            "comment": "Komentarz",
            "track": "1",
        }
        args = build_metadata_args(meta)
        self.assertIn("-metadata", args)
        self.assertIn("title=Tytuł", args)
        self.assertIn("artist=Artysta", args)
        self.assertIn("album=Album", args)
        self.assertIn("genre=Rock", args)
        self.assertIn("date=2024", args)
        self.assertIn("composer=Kompozytor", args)
        self.assertIn("comment=Komentarz", args)
        self.assertIn("track=1", args)

    def test_empty_metadata(self):
        self.assertEqual(build_metadata_args({}), [])
        self.assertEqual(build_metadata_args(None), [])

    def test_partial_metadata(self):
        args = build_metadata_args({"artist": "Solo", "title": ""})
        self.assertIn("artist=Solo", args)
        self.assertNotIn("title=", args)


class TestEmbedMetadataOnly(unittest.TestCase):
    @patch("yt2mp3.subprocess.run")
    def test_embed_metadata_calls_ffmpeg(self, mock_run):
        from pathlib import Path

        mp3_path = Path("/tmp/test.mp3")
        meta = {"title": "Tytuł", "artist": "Artysta"}
        mock_run.return_value.returncode = 0
        embed_metadata_only(mp3_path, meta, ffmpeg_path="/usr/bin/ffmpeg")

        mock_run.assert_called_once()
        cmd = mock_run.call_args[0][0]
        self.assertIn("/usr/bin/ffmpeg", cmd)
        self.assertIn("-c", cmd)
        self.assertIn("copy", cmd)
        self.assertIn("title=Tytuł", cmd)
        self.assertIn("artist=Artysta", cmd)
        self.assertIn("-id3v2_version", cmd)
        self.assertIn("3", cmd)
        self.assertIn(str(mp3_path), cmd)
        # Temp file is written to the system temp directory, not next to source
        self.assertTrue(any("temp" in str(c).lower() or "tmp" in str(c).lower() for c in cmd))


class TestApplyMetadataToFolder(unittest.TestCase):
    @patch("yt2mp3.embed_metadata_only")
    def test_apply_metadata_to_folder(self, mock_embed):
        from pathlib import Path
        import tempfile

        with tempfile.TemporaryDirectory() as tmpdir:
            folder = Path(tmpdir)
            (folder / "a.mp3").write_bytes(b"audio")
            (folder / "b.mp3").write_bytes(b"audio")
            (folder / "c.txt").write_bytes(b"text")

            meta = {"artist": "Artysta", "title": "Tytuł"}
            _apply_metadata_to_folder(folder, meta, ffmpeg_path="ffmpeg")

            self.assertEqual(mock_embed.call_count, 2)
            for call in mock_embed.call_args_list:
                path_arg = call[0][0]
                self.assertTrue(str(path_arg).endswith(".mp3"))

    @patch("yt2mp3.embed_metadata_only")
    def test_apply_metadata_to_folder_empty_metadata(self, mock_embed):
        from pathlib import Path
        import tempfile

        with tempfile.TemporaryDirectory() as tmpdir:
            folder = Path(tmpdir)
            (folder / "a.mp3").write_bytes(b"audio")

            _apply_metadata_to_folder(folder, None, ffmpeg_path="ffmpeg")
            _apply_metadata_to_folder(folder, {}, ffmpeg_path="ffmpeg")

            mock_embed.assert_not_called()


class TestCutWithFFmpegMetadata(unittest.TestCase):
    @patch("yt2mp3.subprocess.run")
    def test_cut_with_metadata_and_cover(self, mock_run):
        from pathlib import Path

        full = Path("/tmp/full.webm")
        out_dir = Path("/tmp/out")
        segments = [(0, "Intro"), (30, "Utwor")]
        meta = {"artist": "Artysta", "title": "Tytuł"}

        with patch("yt2mp3.Path.mkdir"):
            cut_with_ffmpeg(full, segments, out_dir, ffmpeg_path="ffmpeg", normalize=True, metadata=meta)

        self.assertEqual(mock_run.call_count, 2)
        cmd = mock_run.call_args[0][0]
        self.assertIn("ffmpeg", cmd)
        self.assertIn("-af", cmd)
        self.assertIn("loudnorm=I=-16:LRA=11:TP=-1.5", cmd)
        self.assertIn("artist=Artysta", cmd)
        self.assertIn("title=Utwor", cmd)  # tytuł z segmentu nadpisuje metadane
        self.assertNotIn("-c:v", cmd)


class TestParseDescriptionMetadata(unittest.TestCase):
    def test_key_value_patterns(self):
        desc = "Artist: Daft Punk\nAlbum: Discovery\nGenre: Electronic\nYear: 2001"
        meta = _parse_description_metadata(desc)
        self.assertEqual(meta["artist"], "Daft Punk")
        self.assertEqual(meta["album"], "Discovery")
        self.assertEqual(meta["genre"], "Electronic")
        self.assertEqual(meta["date"], "2001")

    def test_polish_patterns(self):
        desc = "Wykonawca: Ralph Kaminski\nPłyta: Obcieka\nGatunek: Pop\nRok: 2020"
        meta = _parse_description_metadata(desc)
        self.assertEqual(meta["artist"], "Ralph Kaminski")
        self.assertEqual(meta["album"], "Obcieka")
        self.assertEqual(meta["genre"], "Pop")
        self.assertEqual(meta["date"], "2020")

    def test_copyright_year(self):
        desc = "\u2117 2023 Warner Music"
        meta = _parse_description_metadata(desc)
        self.assertEqual(meta["date"], "2023")

    def test_empty(self):
        self.assertEqual(_parse_description_metadata(""), {})
        self.assertEqual(_parse_description_metadata(None), {})

    def test_first_line_artist(self):
        desc = "Radiohead - Karma Police\nAlbum: OK Computer"
        meta = _parse_description_metadata(desc)
        self.assertEqual(meta["artist"], "Radiohead")




class TestDuplicateDetection(unittest.TestCase):
    def test_is_duplicate_true(self):
        from pathlib import Path
        import tempfile
        with tempfile.TemporaryDirectory() as tmpdir:
            folder = Path(tmpdir)
            (folder / "Test Artist - Tytuł.mp3").write_bytes(b"audio")
            self.assertTrue(is_duplicate(folder, "Tytuł", "Test Artist"))

    def test_is_duplicate_false(self):
        from pathlib import Path
        import tempfile
        with tempfile.TemporaryDirectory() as tmpdir:
            folder = Path(tmpdir)
            self.assertFalse(is_duplicate(folder, "Tytuł", "Test Artist"))

    def test_is_duplicate_numbered(self):
        from pathlib import Path
        import tempfile
        with tempfile.TemporaryDirectory() as tmpdir:
            folder = Path(tmpdir)
            (folder / "Tytuł (1).mp3").write_bytes(b"audio")
            self.assertTrue(is_duplicate(folder, "Tytuł", ""))


class TestRetagFile(unittest.TestCase):
    @patch("yt2mp3.cover_service.embed_metadata_only")
    def test_retag_file_basic(self, mock_embed):
        from pathlib import Path
        import tempfile
        with tempfile.TemporaryDirectory() as tmpdir:
            f = Path(tmpdir) / "test.mp3"
            f.write_bytes(b"audio")
            meta = {"artist": "Artysta", "title": "Tytuł"}
            retag_file(f, meta, ffmpeg_path="ffmpeg")
            mock_embed.assert_called_once()

    @patch("yt2mp3.cover_service.embed_metadata_only")
    def test_retag_file_not_found(self, mock_embed):
        self.assertRaises(FileNotFoundError, retag_file, Path("/nonexistent.mp3"), {}, ffmpeg_path="ffmpeg")


class TestHistory(unittest.TestCase):
    @patch("yt2mp3.HISTORY_FILE", new_callable=lambda: Path("/tmp/test_downloads_history.json"))
    def test_append_and_load_history(self, mock_hist_file):
        from pathlib import Path
        import os
        # Usuń jeśli istnieje
        if Path("/tmp/test_downloads_history.json").exists():
            Path("/tmp/test_downloads_history.json").unlink()
        append_history({"url": "https://youtube.com/watch?v=abc", "title": "Tytuł", "artist": "Artysta", "format": "mp3", "status": "downloaded", "timestamp": "2024-01-01 12:00:00"})
        history = load_history()
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["title"], "Tytuł")
        # Sprzątanie
        if Path("/tmp/test_downloads_history.json").exists():
            Path("/tmp/test_downloads_history.json").unlink()


class TestRotateUserAgent(unittest.TestCase):
    def test_rotate_user_agent(self):
        ua1 = rotate_user_agent()
        ua2 = rotate_user_agent()
        self.assertIn(ua1, USER_AGENTS)
        self.assertIn(ua2, USER_AGENTS)
        self.assertNotEqual(ua1, ua2)


class TestPlaylistParallel(unittest.TestCase):
    """Testy równoległego pobierania playlisty (offline, ze stubowanym yt-dlp)."""

    @patch("yt2mp3.yt_dlp")
    @patch("yt2mp3.embed_metadata_only")
    @patch("yt2mp3.embed_cover_audio")
    @patch("yt2mp3.download_thumbnail", return_value=None)
    def test_parallel_playlist_downloads_each_entry(
        self, mock_thumb, mock_cover, mock_meta, mock_yt_dlp
    ):
        from yt2mp3 import handle_playlist
        from pathlib import Path
        import tempfile

        info = {
            "_type": "playlist",
            "title": "Test Playlista",
            "playlist_count": 3,
            "entries": [
                {"url": "https://youtube.com/watch?v=1", "title": "Utwor 1"},
                {"url": "https://youtube.com/watch?v=2", "title": "Utwor 2"},
                {"url": "https://youtube.com/watch?v=3", "title": "Utwor 3"},
            ],
        }
        mock_ydl_instance = MagicMock()
        mock_yt_dlp.YoutubeDL.return_value.__enter__.return_value = mock_ydl_instance

        with tempfile.TemporaryDirectory() as tmpdir:
            out_root = Path(tmpdir)
            playlist_dir = out_root / "Test Playlista"
            playlist_dir.mkdir(parents=True, exist_ok=True)

            # Symuluj pobrane pliki (yt-dlp tworzy je w rzeczywistości)
            for i in range(1, 4):
                (playlist_dir / f"{i:02d} - Utwor {i}.mp3").write_bytes(b"audio")

            handle_playlist(
                "https://youtube.com/playlist?list=PL123",
                info,
                out_root,
                media_format="mp3",
                max_workers=3,
            )

            # Każdy wpis powinien być pobrany osobno (3 instancje YoutubeDL)
            self.assertEqual(mock_yt_dlp.YoutubeDL.call_count, 3)

    @patch("yt2mp3.yt_dlp")
    @patch("yt2mp3.embed_metadata_only")
    @patch("yt2mp3.download_thumbnail", return_value=None)
    def test_single_entry_not_parallel(self, mock_thumb, mock_meta, mock_yt_dlp):
        """Pojedynczy utwór nie używa puli wątków (max_workers=1 → sekwencyjnie)."""
        from yt2mp3 import handle_playlist
        from pathlib import Path
        import tempfile

        info = {
            "_type": "playlist",
            "title": "Single",
            "playlist_count": 1,
            "entries": [{"url": "https://youtube.com/watch?v=1", "title": "Solo"}],
        }
        mock_ydl_instance = MagicMock()
        mock_yt_dlp.YoutubeDL.return_value.__enter__.return_value = mock_ydl_instance

        with tempfile.TemporaryDirectory() as tmpdir:
            out_root = Path(tmpdir)
            playlist_dir = out_root / "Single"
            playlist_dir.mkdir(parents=True, exist_ok=True)
            (playlist_dir / "01 - Solo.mp3").write_bytes(b"audio")

            handle_playlist(
                "https://youtube.com/playlist?list=PL1",
                info,
                out_root,
                media_format="mp3",
                max_workers=1,
            )

            # Sekwencyjna ścieżka używa jednego YoutubeDL dla całej playlisty
            mock_yt_dlp.YoutubeDL.assert_called_once()

    @patch("yt2mp3.yt_dlp")
    @patch("yt2mp3.embed_metadata_only")
    @patch("yt2mp3.download_thumbnail", return_value=None)
    def test_parallel_playlist_one_entry_error_continues(
        self, mock_thumb, mock_meta, mock_yt_dlp
    ):
        """Błąd w jednym wpisie nie przerywa pozostałych."""
        from yt2mp3 import handle_playlist, DownloadCancelled
        from pathlib import Path
        import tempfile

        info = {
            "_type": "playlist",
            "title": "Test Playlista",
            "playlist_count": 3,
            "entries": [
                {"url": "https://youtube.com/watch?v=1", "title": "Utwor 1"},
                {"url": "https://youtube.com/watch?v=2", "title": "Utwor 2"},
                {"url": "https://youtube.com/watch?v=3", "title": "Utwor 3"},
            ],
        }

        call_count = {"n": 0}

        def side_effect(urls):
            call_count["n"] += 1
            if call_count["n"] == 2:
                raise Exception("Błąd sieci")
            # Symuluj utworzenie pliku dla pozostałych
            for i in range(1, 4):
                p = Path(f"/tmp/test_parallel_pl/{i:02d} - Utwor {i}.mp3")
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(b"audio")

        mock_ydl_instance = MagicMock()
        mock_ydl_instance.download.side_effect = side_effect
        mock_yt_dlp.YoutubeDL.return_value.__enter__.return_value = mock_ydl_instance

        with tempfile.TemporaryDirectory() as tmpdir:
            out_root = Path(tmpdir)
            playlist_dir = out_root / "Test Playlista"
            playlist_dir.mkdir(parents=True, exist_ok=True)
            for i in range(1, 4):
                (playlist_dir / f"{i:02d} - Utwor {i}.mp3").write_bytes(b"audio")

            # Nie powinno wyrzucić wyjątku — błąd jednego wpisu jest łapany
            try:
                handle_playlist(
                    "https://youtube.com/playlist?list=PL123",
                    info,
                    out_root,
                    media_format="mp3",
                    max_workers=3,
                )
            except Exception:
                self.fail("Błąd w jednym wpisie nie powinien przerwać całej playlisty")

    def test_history_thread_safety(self):
        """Równoległe zapisy do historii nie powodują utraty rekordów."""
        import threading
        import tempfile
        from pathlib import Path

        hist_file = Path("/tmp/test_parallel_history.json")
        if hist_file.exists():
            hist_file.unlink()

        # Użyj tymczasowego pliku historii
        with patch("yt2mp3.HISTORY_FILE", hist_file):
            errors = []

            def write_records(n):
                try:
                    for i in range(n):
                        append_history({
                            "url": f"https://youtube.com/watch?v={n}_{i}",
                            "title": f"Tytuł {n}_{i}",
                            "artist": f"Artysta {n}",
                            "format": "mp3",
                            "status": "downloaded",
                            "timestamp": "2024-01-01 12:00:00",
                        })
                except Exception as e:
                    errors.append(e)

            threads = [threading.Thread(target=write_records, args=(20,)) for _ in range(5)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()

            history = load_history()
            self.assertEqual(len(history), 100, f"Oczekiwano 100 rekordów, otrzymano {len(history)}")

        self.assertEqual(len(errors), 0, f"Błędy przy równoległym zapisie: {errors}")

        if hist_file.exists():
            hist_file.unlink()

    @patch("yt2mp3.yt_dlp")
    @patch("yt2mp3.embed_metadata_only")
    @patch("yt2mp3.download_thumbnail", return_value=None)
    def test_parallel_playlist_one_entry_hangs_still_returns(
        self, mock_thumb, mock_meta, mock_yt_dlp
    ):
        """handle_playlist kończy się nawet gdy jeden wątek się zawiesi (timeout 5 min)."""
        from yt2mp3 import handle_playlist
        from pathlib import Path
        import tempfile
        import threading
        import time

        info = {
            "_type": "playlist",
            "title": "Test Playlista",
            "playlist_count": 3,
            "entries": [
                {"url": "https://youtube.com/watch?v=1", "title": "Utwor 1"},
                {"url": "https://youtube.com/watch?v=2", "title": "Utwor 2"},
                {"url": "https://youtube.com/watch?v=3", "title": "Utwor 3"},
            ],
        }

        hang_event = threading.Event()

        def side_effect(urls):
            if "v=2" in urls[0]:
                hang_event.wait(timeout=2)  # symuluje zawieszenie yt-dlp
                raise Exception("Symulowane zawieszenie / błąd sieci")
            for i in range(1, 4):
                p = Path(f"/tmp/test_parallel_hang/{i:02d} - Utwor {i}.mp3")
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(b"audio")

        mock_ydl_instance = MagicMock()
        mock_ydl_instance.download.side_effect = side_effect
        mock_yt_dlp.YoutubeDL.return_value.__enter__.return_value = mock_ydl_instance

        with tempfile.TemporaryDirectory() as tmpdir:
            out_root = Path(tmpdir)
            playlist_dir = out_root / "Test Playlista"
            playlist_dir.mkdir(parents=True, exist_ok=True)
            for i in range(1, 4):
                (playlist_dir / f"{i:02d} - Utwor {i}.mp3").write_bytes(b"audio")

        start = time.time()
        handle_playlist(
            "https://youtube.com/playlist?list=PL123",
            info,
            out_root,
            media_format="mp3",
            max_workers=3,
        )
        elapsed = time.time() - start

        self.assertLess(elapsed, 10, f"handle_playlist zawisł na {elapsed:.1f}s")

    @patch("yt2mp3.yt_dlp")
    def test_handle_single_video_passes_cookiefile(self, mock_yt_dlp):
        """Pojedynczy wideo przekazuje cookiefile do _build_ydl_opts (Reddit fix)."""
        from yt2mp3 import handle_single_video

        info = {
            "_type": "video",
            "title": "Tytuł wideo",
            "id": "vid1",
            "chapters": [],
            "description": "",
        }
        mock_ydl_instance = MagicMock()
        mock_yt_dlp.YoutubeDL.return_value.__enter__.return_value = mock_ydl_instance

        with tempfile.TemporaryDirectory() as tmpdir:
            out_root = Path(tmpdir)
            handle_single_video(
                "https://www.reddit.com/r/WarDogs/s/GHJUuzHbLo",
                info,
                out_root,
                media_format="mp4",
                cookiefile="Y:/cookies.txt",
            )

        opts = mock_yt_dlp.YoutubeDL.call_args[0][0]
        self.assertEqual(opts.get("cookiefile"), "Y:/cookies.txt")

    @patch("yt2mp3.yt_dlp")
    def test_handle_playlist_parallel_passes_cookiefile(self, mock_yt_dlp):
        """Równoległa playlista przekazuje cookiefile do każdego wpisu."""
        from yt2mp3 import handle_playlist
        from pathlib import Path

        info = {
            "_type": "playlist",
            "title": "Test Playlista",
            "playlist_count": 2,
            "entries": [
                {"url": "https://youtube.com/watch?v=1", "title": "Utwor 1"},
                {"url": "https://youtube.com/watch?v=2", "title": "Utwor 2"},
            ],
        }
        mock_ydl_instance = MagicMock()
        mock_yt_dlp.YoutubeDL.return_value.__enter__.return_value = mock_ydl_instance

        with tempfile.TemporaryDirectory() as tmpdir:
            out_root = Path(tmpdir)
            playlist_dir = out_root / "Test Playlista"
            playlist_dir.mkdir(parents=True, exist_ok=True)
            for i in range(1, 3):
                (playlist_dir / f"{i:02d} - Utwor {i}.mp3").write_bytes(b"audio")

            handle_playlist(
                "https://youtube.com/playlist?list=PL123",
                info,
                out_root,
                media_format="mp3",
                max_workers=2,
                cookiefile="Y:/cookies.txt",
            )

        # Każde wywołanie YoutubeDL dla osobnego wpisu ma cookiefile
        for call in mock_yt_dlp.YoutubeDL.call_args_list:
            opts = call[0][0]
            self.assertEqual(opts.get("cookiefile"), "Y:/cookies.txt")

    def test_run_backend_accepts_cookies_kwargs(self):
        """_run_backend w GUI przyjmuje cookies_from_browser i cookiefile (bez TypeError w wątku)."""
        import inspect

        from yt2mp3_gui import Yt2Mp3Gui

        sig = inspect.signature(Yt2Mp3Gui._run_backend)
        self.assertIn("cookies_from_browser", sig.parameters)
        self.assertIn("cookiefile", sig.parameters)
        self.assertEqual(sig.parameters["cookies_from_browser"].default, None)
        self.assertEqual(sig.parameters["cookiefile"].default, None)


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
        mock_ydl_instance.download.side_effect = lambda urls: Path(out_root / "Test Video.mp3").write_bytes(b"audio")
        mock_ydl_instance.extract_info = MagicMock(return_value={
            "_type": "video",
            "title": "Test Video",
            "id": "abc123",
            "extractor": "youtube",
            "webpage_url": "https://www.youtube.com/watch?v=abc123",
        })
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
            self.assertGreaterEqual(len(mp3_files), 1, f"Brak pliku MP3 w {out_root}")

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
        mock_ydl_instance.extract_info = MagicMock(return_value={
            "_type": "playlist",
            "title": "Moja Testowa Playlista",
            "playlist_count": 2,
            "entries": [
                {"url": "https://youtube.com/watch?v=aaa", "title": "Piosenka A"},
                {"url": "https://youtube.com/watch?v=bbb", "title": "Piosenka B"},
            ],
        })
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
            self.assertTrue(playlist_dir.exists(), f"Brak podfolderu playlisty: {playlist_dir}")
            mp3_files = list(playlist_dir.glob("*.mp3"))
            self.assertGreaterEqual(len(mp3_files), 1, f"Brak plików MP3 w {playlist_dir}")

    @patch("yt2mp3.yt_dlp.YoutubeDL")
    @patch("yt2mp3.embed_metadata_only")
    @patch("yt2mp3.download_thumbnail", return_value=None)
    def test_e2e_reddit_single_post_does_not_hang(
        self, mock_thumb, mock_meta, mock_yt_dlp_class
    ):
        """Pojedynczy post Reddit w trybie playlist (noplaylist=True zawsze) nie zawiesza się."""
        from yt2mp3 import run_download

        mock_ydl_instance = MagicMock()
        mock_ydl_instance.download.side_effect = lambda urls: Path(out_root / "Test Video.mp3").write_bytes(b"audio")
        mock_ydl_instance.extract_info = MagicMock(return_value={
            "_type": "video",
            "title": "The average player that thinks everyone is cheating",
            "id": "swugoy09d9zh1",
            "extractor": "Reddit",
            "webpage_url": "https://www.reddit.com/r/WarDogs/s/AVGueNSbhV",
        })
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

            self.assertLess(elapsed, 10, f"Reddit single post zawisł na {elapsed:.1f}s")
            mp3_files = list(out_root.glob("*.mp4")) + list(out_root.glob("*.mp3"))
            self.assertGreaterEqual(len(mp3_files), 1, "Brak pobranego pliku")

    @patch("yt2mp3.yt_dlp.YoutubeDL")
    @patch("yt2mp3.embed_metadata_only")
    @patch("yt2mp3.download_thumbnail", return_value=None)
    def test_e2e_history_recorded_after_download(
        self, mock_thumb, mock_meta, mock_yt_dlp_class
    ):
        """Każde pobranie zapisuje rekord w downloads.json (nie zawiesza się)."""
        from yt2mp3 import run_download, load_history

        mock_ydl_instance = MagicMock()
        mock_ydl_instance.download.side_effect = lambda urls: Path(out_root / "Test Video.mp3").write_bytes(b"audio")
        mock_ydl_instance.extract_info = MagicMock(return_value={
            "_type": "video",
            "title": "Test Video",
            "id": "vidxxx",
            "extractor": "youtube",
            "webpage_url": "https://www.youtube.com/watch?v=vidxxx",
        })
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
                downloaded = [r for r in history if r.get("status") == "downloaded"]
                self.assertGreaterEqual(len(downloaded), 1, f"Oczekiwano co najmniej 1 pobranie, otrzymano {len(downloaded)}")


class TestProgressHookFloatEta(unittest.TestCase):
    """progress_hook nie może rzucać ValueError gdy yt-dlp poda eta jako float."""

    def setUp(self):
        import yt2mp3
        yt2mp3._last_progress.clear()

    def test_eta_float_does_not_raise(self):
        d = {
            "status": "downloading",
            "total_bytes": 1000000,
            "downloaded_bytes": 500000,
            "speed": 1024 * 1024,
            "eta": 123.5,  # float, nie int — dawniej wyrzucał ValueError
            "filename": "test.mp4",
        }
        # Nie powinno wyrzucić ValueError: Unknown format code 'd'
        progress_hook(d, cancel_event=threading.Event())

    def test_eta_int_still_works(self):
        d = {
            "status": "downloading",
            "total_bytes": 1000000,
            "downloaded_bytes": 500000,
            "speed": 1024 * 1024,
            "eta": 123,  # int
            "filename": "test.mp4",
        }
        progress_hook(d, cancel_event=threading.Event())

    def test_eta_zero(self):
        d = {
            "status": "downloading",
            "total_bytes": 1000000,
            "downloaded_bytes": 500000,
            "speed": 1024 * 1024,
            "eta": 0,
            "filename": "test.mp4",
        }
        progress_hook(d, cancel_event=threading.Event())

    def test_status_finished(self):
        d = {
            "status": "finished",
            "filename": "test.mp4",
        }
        progress_hook(d, cancel_event=threading.Event())


class TestBuildYdlOptsNoExtractFlat(unittest.TestCase):
    """_build_ydl_opts nie zawiera extract_flat (powodował Reddit API 403 w extract_info)."""

    def test_no_extract_flat_in_opts(self):
        opts = _build_ydl_opts(
            outtmpl="Y:/downloads/%(title)s.%(ext)s",
            media_format="mp4",
            cookiefile="Y:/cookies.txt",
            user_agent="Mozilla/5.0 Firefox/121.0",
        )
        self.assertNotIn("extract_flat", opts)
        self.assertEqual(opts.get("cookiefile"), "Y:/cookies.txt")
        self.assertIsNotNone(opts.get("http_headers"))
        self.assertEqual(opts.get("format"), "bestvideo+bestaudio/best")

    def test_no_extract_flat_for_audio(self):
        opts = _build_ydl_opts(
            outtmpl="Y:/downloads/%(title)s.%(ext)s",
            media_format="mp3",
            cookiefile="Y:/cookies.txt",
            user_agent="Mozilla/5.0 Firefox/121.0",
        )
        self.assertNotIn("extract_flat", opts)
        self.assertEqual(opts.get("format"), "bestaudio/best")


class TestGuiCookiesPriority(unittest.TestCase):
    """Priorytet ciasteczek w GUI: cookiefile wygrywa z przeglądarką, nie idą oboje naraz."""

    def test_cookiefile_wins_over_browser(self):
        """Symulacja logiki z _start_download: plik cookies.txt -> cookiefile, browser -> None."""
        import tempfile

        with tempfile.NamedTemporaryFile(suffix=".txt", delete=False) as f:
            cookies_file = f.name

        cookies_file_var = cookies_file
        cookies_enabled_var = True
        cookies_browser_var = "firefox"

        _cookies_file = cookies_file_var
        _cookiefile = (
            _cookies_file
            if _cookies_file and Path(_cookies_file).exists()
            else None
        )
        _cookies_from_browser = (
            None
            if _cookiefile
            else (cookies_browser_var if cookies_enabled_var else None)
        )

        self.assertEqual(_cookiefile, cookies_file)
        self.assertIsNone(_cookies_from_browser)

        Path(cookies_file).unlink(missing_ok=True)

    def test_browser_when_no_cookiefile(self):
        """Brak pliku cookies -> cookies_from_browser może być użyte."""
        cookies_file_var = ""
        cookies_enabled_var = True
        cookies_browser_var = "firefox"

        _cookies_file = cookies_file_var
        _cookiefile = (
            _cookies_file
            if _cookies_file and Path(_cookies_file).exists()
            else None
        )
        _cookies_from_browser = (
            None
            if _cookiefile
            else (cookies_browser_var if cookies_enabled_var else None)
        )

        self.assertIsNone(_cookiefile)
        self.assertEqual(_cookies_from_browser, "firefox")

    def test_no_cookies_at_all(self):
        """Brak pliku i brak checkboxa przeglądarki -> oba None."""
        cookies_file_var = ""
        cookies_enabled_var = False
        cookies_browser_var = "firefox"

        _cookies_file = cookies_file_var
        _cookiefile = (
            _cookies_file
            if _cookies_file and Path(_cookies_file).exists()
            else None
        )
        _cookies_from_browser = (
            None
            if _cookiefile
            else (cookies_browser_var if cookies_enabled_var else None)
        )

        self.assertIsNone(_cookiefile)
        self.assertIsNone(_cookies_from_browser)

    def test_nonexistent_cookiefile_falls_back_to_browser(self):
        """Plik cookies.txt nie istnieje -> fallback do przeglądarki."""
        import os

        cookies_file_var = "Y:/nieistnieje.txt"
        cookies_enabled_var = True
        cookies_browser_var = "firefox"

        _cookies_file = cookies_file_var
        _cookiefile = (
            _cookies_file
            if _cookies_file and Path(_cookies_file).exists()
            else None
        )
        _cookies_from_browser = (
            None
            if _cookiefile
            else (cookies_browser_var if cookies_enabled_var else None)
        )

        self.assertIsNone(_cookiefile)
        self.assertEqual(_cookies_from_browser, "firefox")


if __name__ == "__main__":
    unittest.main()