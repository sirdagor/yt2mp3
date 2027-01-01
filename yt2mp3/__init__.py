#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
yt2mp3 — audio/video downloader backend for any service supported by yt-dlp.

Package split into modules (PR 3):
  yt2mp3/metadata.py      — pure: safe_name, time_to_seconds, extract_metadata_from_info,
                             parse_description_timestamps, build_metadata_args, merge_metadata
  yt2mp3/history.py       — pure: rotate_user_agent, USER_AGENTS, get_user_agent_for_label,
                             resolve_user_agent_value, is_duplicate
  yt2mp3/history_repository.py — append_history, load_history, HISTORY_FILE, _HISTORY_LOCK
  yt2mp3/ffmpeg_utils.py  — pure: find_ffmpeg, _ffmpeg_candidates, _no_window_kwargs,
                             download_thumbnail
  yt2mp3/spotify_utils.py — pure: is_spotify_url, get_spotify_resource_type,
                             find_spotdl_command, parse_spotify_track_html,
                             fetch_spotify_track_metadata, _format_download_error,
                             is_twitch_url, is_youtube_mix_with_video
  yt2mp3/yt_dlp_utils.py  — pure: _build_ydl_opts, _YdlLogger
  yt2mp3/download_service.py — run_download, handle_single_video, handle_playlist,
                                download_single_audio, download_spotify_track_fallback,
                                handle_spotify, download_spotify_with_spotdl,
                                _make_entry_progress_hook, _apply_metadata_to_folder,
                                _download_playlist_entry, _handle_playlist_sequential,
                                _handle_playlist_parallel, parse_m3u8_segments,
                                _unique_output_path
  yt2mp3/live_service.py  — record_live_stream, record_twitch_live_no_ads
  yt2mp3/cover_service.py — embed_cover_audio, embed_metadata_only, retag_file,
                             cut_with_ffmpeg

All functions that tests patch (patch("yt2mp3.X")) remain importable as
yt2mp3.NazwaFunkcji via re-export below, so mock.patch keeps working.
"""

import argparse
from collections import deque
from concurrent.futures import ThreadPoolExecutor, as_completed
import html as html_lib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import yt_dlp

try:
    import browser_cookie3  # noqa: F401
    _BROWSER_COOKIE3_AVAILABLE = True
except ImportError:
    _BROWSER_COOKIE3_AVAILABLE = False


def die(msg, code=1):
    print(f"BŁĄD: {msg}")
    sys.exit(code)


# Tłumaczenia błędów z zewnętrznego pliku JSON (nie na sztywno w kodzie)
import json as _json
import os as _os

if getattr(sys, "frozen", False):
    # PyInstaller: szukaj translations.json w kilku lokalizacjach (odporne na brak danych w bundle)
    _EXE_DIR = _os.path.dirname(sys.executable)
    _ARGV0_DIR = _os.path.dirname(_os.path.abspath(sys.argv[0] if sys.argv else ""))
    _CWD = _os.getcwd()
    _CANDIDATES = [
        _os.path.join(_EXE_DIR, "translations.json"),
        _os.path.join(_ARGV0_DIR, "translations.json"),
        _os.path.join(sys._MEIPASS, "translations.json"),
        _os.path.join(_CWD, "translations.json"),
    ]
    _ERROR_TRANS_PATH = next((p for p in _CANDIDATES if _os.path.exists(p)), None)
    if _ERROR_TRANS_PATH is None:
        raise FileNotFoundError(
            "Nie znaleziono pliku translations.json obok aplikacji. "
            "Skopiuj translations.json do folderu z .exe lub uruchom z poziomu kodu źródłowego."
        )
else:
    _ERROR_TRANS_PATH = _os.path.join(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), "translations.json")
with open(_ERROR_TRANS_PATH, encoding="utf-8") as _f:
    _ERROR_TRANS_DATA = _json.load(_f)
_ERROR_TRANSLATIONS = _ERROR_TRANS_DATA["translations"]


def _t_error(key, lang="pl", **kwargs):
    """Tłumaczenie komunikatu błędu z translations.json (fallback na klucz)."""
    text = _ERROR_TRANSLATIONS.get(lang, _ERROR_TRANSLATIONS["pl"]).get(key, key)
    if kwargs:
        try:
            return text.format(**kwargs)
        except (KeyError, IndexError):
            return text
    return text


def _is_auth_required(msg: str) -> bool:
    """Wykrywa błędy wymagające zalogowania się (np. Reddit 403 / Account authentication required)."""
    low = (msg or "").lower()
    return "account authentication is required" in low or ("403" in low and "reddit" in low)


class DownloadCancelled(Exception):
    """Raised when the user cancels the current download."""


class JobContext:
    """Per-task context replacing global cancel/progress state.

    Holds the cancel event, progress tracking state and locks for a single
    download job. Multiple jobs can run in parallel without clobbering each
    other's progress or cancellation signals.
    """

    def __init__(self, cancel_event=None):
        self.cancel_event = cancel_event if cancel_event is not None else threading.Event()
        self.progress_lock = threading.Lock()
        self.last_progress = {}
        self.current_playlist_total = None
        self.last_item_reported = None

    def is_cancelled(self):
        return self.cancel_event.is_set()

    def check_cancelled(self):
        if self.is_cancelled():
            raise DownloadCancelled("Anulowano przez użytkownika.")


def _is_cancelled(cancel_event=None):
    ev = cancel_event if cancel_event is not None else _active_cancel_event
    return ev is not None and ev.is_set()


def _check_cancelled(cancel_event=None):
    if _is_cancelled(cancel_event):
        raise DownloadCancelled("Anulowano przez użytkownika.")


# ── yt-dlp hooks (patched by tests) ──
def progress_hook(d, cancel_event=None, job_context=None):
    """Displays yt-dlp download progress in console / GUI logs.

    If ``job_context`` is given, uses its per-job state instead of module
    globals. ``cancel_event`` is kept for backward compatibility with tests.
    """
    if job_context is not None:
        job_context.check_cancelled()
        _progress_hook_with_ctx(d, job_context)
        return
    _check_cancelled(cancel_event)
    _progress_hook_legacy(d, cancel_event)


def _progress_hook_with_ctx(d, ctx):
    info = d.get("info_dict") or {}
    idx = info.get("playlist_index")
    total = info.get("n_entries") or ctx.current_playlist_total
    if idx and total:
        item_key = (int(idx), int(total))
        with ctx.progress_lock:
            if item_key != ctx.last_item_reported:
                ctx.last_item_reported = item_key
                print(f"[item] {item_key[0]}/{item_key[1]}", flush=True)

    status = d.get("status")
    if status == "downloading":
        total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
        downloaded = d.get("downloaded_bytes") or 0
        is_live = bool(info.get("is_live")) or (total == 0 and downloaded > 0)
        speed = d.get("speed") or 0
        eta = d.get("eta") or 0
        filename = Path(d.get("filename") or "").name
        speed_mb = speed / 1024 / 1024 if speed else 0

        key = filename
        now = time.time()
        with ctx.progress_lock:
            last = ctx.last_progress.get(key)

        if is_live:
            downloaded_mb = downloaded / 1024 / 1024
            if last is not None and abs(downloaded_mb - last[0]) < 1.0 and abs(now - last[1]) < 1.0:
                return
            with ctx.progress_lock:
                ctx.last_progress[key] = (downloaded_mb, now)
            print(f"[download] LIVE  {downloaded_mb:.2f}MiB at {speed_mb:.2f}MiB/s  {filename}", flush=True)
            return

        pct = (downloaded / total * 100) if total else 0.0
        with ctx.progress_lock:
            last = ctx.last_progress.get(key)
            if last is not None and abs(pct - last[0]) < 1.0 and abs(now - last[1]) < 1.0:
                return
            ctx.last_progress[key] = (pct, now)

        eta_str = f"{int(eta):02d}:{int(eta % 60):02d}" if eta else "--:--"
        total_mb = total / 1024 / 1024 if total else 0
        print(
            f"[download] {pct:5.1f}% of {total_mb:.2f}MiB at {speed_mb:.2f}MiB/s ETA {eta_str}  {filename}",
            flush=True,
        )
    elif status == "finished":
        filename = Path(d.get("filename") or "").name
        print(f"[download] Zakończono pobieranie: {filename}")
        with ctx.progress_lock:
            ctx.last_progress.pop(filename, None)


def _progress_hook_legacy(d, cancel_event=None):
    """Legacy hook using module globals — kept for backward compatibility."""
    global _last_item_reported
    _check_cancelled(cancel_event)

    info = d.get("info_dict") or {}
    idx = info.get("playlist_index")
    total = info.get("n_entries") or _current_playlist_total
    if idx and total:
        item_key = (int(idx), int(total))
        with _PROGRESS_LOCK:
            if item_key != _last_item_reported:
                _last_item_reported = item_key
                print(f"[item] {item_key[0]}/{item_key[1]}", flush=True)

    status = d.get("status")
    if status == "downloading":
        total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
        downloaded = d.get("downloaded_bytes") or 0
        is_live = bool(info.get("is_live")) or (total == 0 and downloaded > 0)
        speed = d.get("speed") or 0
        eta = d.get("eta") or 0
        filename = Path(d.get("filename") or "").name
        speed_mb = speed / 1024 / 1024 if speed else 0

        key = filename
        now = time.time()
        with _PROGRESS_LOCK:
            last = _last_progress.get(key)

        if is_live:
            downloaded_mb = downloaded / 1024 / 1024
            if last is not None and abs(downloaded_mb - last[0]) < 1.0 and abs(now - last[1]) < 1.0:
                return
            with _PROGRESS_LOCK:
                _last_progress[key] = (downloaded_mb, now)
            print(f"[download] LIVE  {downloaded_mb:.2f}MiB at {speed_mb:.2f}MiB/s  {filename}", flush=True)
            return

        pct = (downloaded / total * 100) if total else 0.0
        with _PROGRESS_LOCK:
            last = _last_progress.get(key)
            if last is not None and abs(pct - last[0]) < 1.0 and abs(now - last[1]) < 1.0:
                return
            _last_progress[key] = (pct, now)

        eta_str = f"{int(eta):02d}:{int(eta % 60):02d}" if eta else "--:--"
        total_mb = total / 1024 / 1024 if total else 0
        print(
            f"[download] {pct:5.1f}% of {total_mb:.2f}MiB at {speed_mb:.2f}MiB/s ETA {eta_str}  {filename}",
            flush=True,
        )
    elif status == "finished":
        filename = Path(d.get("filename") or "").name
        print(f"[download] Zakończono pobieranie: {filename}")
        with _PROGRESS_LOCK:
            _last_progress.pop(filename, None)


def postprocessor_hook(d, job_context=None):
    """Checks for cancellation also during postprocessor conversion (e.g. ffmpeg)."""
    if job_context is not None:
        job_context.check_cancelled()
        return
    _check_cancelled()


def ensure_ffmpeg():
    """Checks ffmpeg availability and returns the path to the executable."""
    ffmpeg_path = find_ffmpeg()
    if ffmpeg_path is None:
        die(
            "ffmpeg nie został znaleziony w PATH.\n"
            "Zainstaluj ffmpeg, np. `winget install ffmpeg`, `choco install ffmpeg` "
            "lub pobierz ze https://ffmpeg.org/download.html i dodaj do PATH."
        )
    bindir = str(Path(ffmpeg_path).parent)
    os.environ["PATH"] = bindir + os.pathsep + os.environ.get("PATH", "")
    if shutil.which("ffmpeg") is None:
        print(
            f"UWAGA: ffmpeg znalezione: {ffmpeg_path}\n"
            f"Dodano {bindir} do PATH dla tej sesji.\n"
            f"Aby dodać na stałe: setx PATH \"%PATH%;{bindir}\" (w PowerShell jako administrator)."
        )
    return ffmpeg_path


# ── Re-exports from submodules (public API, compatibility with tests and GUI) ──
from yt2mp3.metadata import (  # noqa: E402
    safe_name,
    time_to_seconds,
    build_metadata_args,
    extract_metadata_from_info,
    _parse_description_metadata,
    merge_metadata,
    parse_description_timestamps,
    TIMESTAMP_LEADING,
    TIMESTAMP_TRAILING,
)
from yt2mp3.history import (  # noqa: E402
    is_duplicate,
    DEFAULT_OUT,
    TEMP_SUBDIR,
    rotate_user_agent,
    USER_AGENTS,
    get_user_agent_for_label,
    resolve_user_agent_value,
)

# HISTORY_FILE zdefiniowane tutaj (nie w history_repository) aby patch("yt2mp3.HISTORY_FILE")
# w testach działał poprawnie z append_history/load_history z history_repository.
_HISTORY_ENV = os.environ.get("YT2MP3_HISTORY_FILE")
HISTORY_FILE = Path(_HISTORY_ENV) if _HISTORY_ENV else DEFAULT_OUT / "downloads.json"
from yt2mp3.history_repository import (  # noqa: E402
    append_history,
    load_history,
    _HISTORY_LOCK,
)
from yt2mp3.ffmpeg_utils import (  # noqa: E402
    find_ffmpeg,
    _ffmpeg_candidates,
    _no_window_kwargs,
    download_thumbnail,
)
from yt2mp3.spotify_utils import (  # noqa: E402
    is_spotify_url,
    get_spotify_resource_type,
    find_spotdl_command,
    parse_spotify_track_html,
    fetch_spotify_track_metadata,
    _format_download_error,
    is_twitch_url,
    is_youtube_mix_with_video,
)
from yt2mp3.yt_dlp_utils import (  # noqa: E402
    _build_ydl_opts,
    _is_audio_format,
    _is_video_format,
    _YdlLogger,
)

from yt2mp3.download_service import (  # noqa: E402
    run_download,
    handle_single_video,
    handle_playlist,
    download_single_audio,
    download_spotify_track_fallback,
    handle_spotify,
    download_spotify_with_spotdl,
    _make_entry_progress_hook,
    _apply_metadata_to_folder,
    _download_playlist_entry,
    _handle_playlist_sequential,
    _handle_playlist_parallel,
    parse_m3u8_segments,
    _unique_output_path,
)
from yt2mp3.live_service import (  # noqa: E402
    record_live_stream,
    record_twitch_live_no_ads,
)
from yt2mp3.cover_service import (  # noqa: E402
    embed_cover_audio,
    embed_metadata_only,
    retag_file,
    cut_with_ffmpeg,
)


# ── Global state kept for backward compatibility (legacy hook fallback) ──
_active_cancel_event = None
_current_playlist_total = None
_last_item_reported = None
_last_progress = {}

# ── Locki dla bezpieczeństwa wątków (równoległe pobieranie playlist) ──
_PROGRESS_LOCK = threading.Lock()


def main():
    parser = argparse.ArgumentParser(
        description="Downloads audio (MP3) or video (MP4) from all services supported by yt-dlp (YouTube, Spotify, Twitch, Kick, Vimeo, Facebook, Instagram and hundreds more)."
    )
    parser.add_argument("url", nargs="?", help="URL of any yt-dlp supported service")
    parser.add_argument(
        "--out",
        default=str(DEFAULT_OUT),
        help="Destination folder (default: user data dir or YT2MP3_OUT_DIR env)",
    )
    parser.add_argument(
        "--format",
        choices=["mp3", "mp4"],
        default="mp3",
        help="Output format: mp3 (audio VBR q=0) or mp4 (video)",
    )
    parser.add_argument(
        "--embed-thumbnail",
        action="store_true",
        default=False,
        help="Embed thumbnail into MP3 via ffmpeg",
    )
    parser.add_argument(
        "--no-thumbnail",
        action="store_false",
        dest="embed_thumbnail",
        help="Disable thumbnail embedding",
    )
    parser.set_defaults(embed_thumbnail=True)
    parser.add_argument(
        "--normalize",
        action="store_true",
        default=False,
        help="Apply ffmpeg loudnorm (-16 LUFS)",
    )
    parser.add_argument(
        "--artist", default=None, help="Artist override for ID3 tags"
    )
    parser.add_argument(
        "--album", default=None, help="Album override for ID3 tags"
    )
    parser.add_argument(
        "--genre", default=None, help="Genre override for ID3 tags"
    )
    parser.add_argument(
        "--year", default=None, help="Year override for ID3 tags"
    )
    parser.add_argument(
        "--comment", default=None, help="Comment override for ID3 tags"
    )
    parser.add_argument(
        "--proxy", default=None, help="Proxy URL for yt-dlp"
    )
    parser.add_argument(
        "--user-agent", default=None, help="User-Agent string for yt-dlp"
    )
    parser.add_argument(
        "--cookies-from-browser", default=None, help="Browser name for cookie import (e.g. firefox)"
    )
    parser.add_argument(
        "--cookies", default=None, help="Path to cookies.txt file"
    )
    parser.add_argument(
        "--no-playlist", action="store_true", default=False, help="Download single video only"
    )
    parser.add_argument(
        "--playlist", action="store_true", default=False, help="Download full playlist"
    )
    parser.add_argument(
        "--skip-existing", action="store_true", default=False, help="Skip if file already exists"
    )
    parser.add_argument(
        "--force", action="store_true", default=False, help="Force re-download even if file exists"
    )
    parser.add_argument(
        "--workers", type=int, default=1, help="Number of parallel workers for playlists"
    )
    parser.add_argument(
        "--retag", default=None, help="Retag an existing file (path to MP3/MP4)"
    )
    parser.add_argument(
        "--urls-file", default=None, help="File with URLs, one per line"
    )

    args = parser.parse_args()

    if args.retag:
        run_download(
            args.retag,
            out_dir=args.out,
            playlist_mode="single",
            media_format=args.format,
            embed_thumbnail=args.embed_thumbnail,
            normalize=args.normalize,
            metadata=None,
            proxy=args.proxy,
            user_agent=args.user_agent,
            skip_existing=args.skip_existing,
            force=args.force,
            retag=args.retag,
            max_workers=args.workers,
            cookies_from_browser=args.cookies_from_browser,
            cookiefile=args.cookies,
        )
        return

    if args.urls_file:
        try:
            with open(args.urls_file, encoding="utf-8") as f:
                urls = [line.strip() for line in f if line.strip()]
        except OSError as e:
            die(f"Nie można otworzyć pliku z URL: {e}")
        for url in urls:
            run_download(
                url,
                out_dir=args.out,
                playlist_mode="playlist" if args.playlist else "single",
                media_format=args.format,
                embed_thumbnail=args.embed_thumbnail,
                normalize=args.normalize,
                metadata=None,
                proxy=args.proxy,
                user_agent=args.user_agent,
                skip_existing=args.skip_existing,
                force=args.force,
                max_workers=args.workers,
                cookies_from_browser=args.cookies_from_browser,
                cookiefile=args.cookies,
            )
        return

    playlist_mode = "playlist" if args.playlist else ("single" if args.no_playlist else "auto")
    metadata = {}
    if args.artist:
        metadata["artist"] = args.artist
    if args.album:
        metadata["album"] = args.album
    if args.genre:
        metadata["genre"] = args.genre
    if args.year:
        metadata["year"] = args.year
    if args.comment:
        metadata["comment"] = args.comment

    run_download(
        args.url,
        out_dir=args.out,
        playlist_mode=playlist_mode,
        media_format=args.format,
        embed_thumbnail=args.embed_thumbnail,
        normalize=args.normalize,
        metadata=metadata or None,
        proxy=args.proxy,
        user_agent=args.user_agent,
        skip_existing=args.skip_existing,
        force=args.force,
        max_workers=args.workers,
        cookies_from_browser=args.cookies_from_browser,
        cookiefile=args.cookies,
    )


if __name__ == "__main__":
    main()
