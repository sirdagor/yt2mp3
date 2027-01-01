#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
yt2mp3 — audio/video downloader backend for any service supported by yt-dlp.
Package split into modules:
  yt2mp3/metadata.py      — pure: safe_name, time_to_seconds, extract_metadata_from_info, parse_description_timestamps, build_metadata_args, merge_metadata
  yt2mp3/history.py       — pure: append_history, load_history, is_duplicate, HISTORY_FILE, DEFAULT_OUT, rotate_user_agent, USER_AGENTS
  yt2mp3/ffmpeg_utils.py  — pure: find_ffmpeg, _ffmpeg_candidates, _no_window_kwargs, download_thumbnail
  yt2mp3/spotify_utils.py — pure: is_spotify_url, get_spotify_resource_type, find_spotdl_command, parse_spotify_track_html, fetch_spotify_track_metadata, _format_download_error, is_twitch_url, is_youtube_mix_with_video
  yt2mp3/yt_dlp_utils.py  — pure: _build_ydl_opts, _YdlLogger

All functions that tests patch (patch("yt2mp3.X")) or that call patched functions
remain in this module (__init__.py), so mock.patch works as before. Public names
are re-exported for compatibility with GUI (yt2mp3_gui.py) and tests.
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

# ── Global state (accessible via tests as yt2mp3.X) ──
_active_cancel_event = None
_current_playlist_total = None
_last_item_reported = None
_last_progress = {}

# ── Locki dla bezpieczeństwa wątków (równoległe pobieranie playlist) ──
_HISTORY_LOCK = threading.Lock()
_PROGRESS_LOCK = threading.Lock()

# ── Download history (global HISTORY_FILE — tests patch yt2mp3.HISTORY_FILE) ──
HISTORY_FILE = DEFAULT_OUT / "downloads.json"


def append_history(record):
    """Adds a download record to the history file (downloads.json)."""
    try:
        HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
        with _HISTORY_LOCK:
            history = []
            if HISTORY_FILE.exists():
                try:
                    history = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
                    if not isinstance(history, list):
                        history = []
                except (json.JSONDecodeError, OSError):
                    history = []
            history.append(record)
            # Keep only the last 1000 records
            history = history[-1000:]
            HISTORY_FILE.write_text(
                json.dumps(history, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
    except OSError:
        pass


def load_history():
    """Loads download history from downloads.json."""
    try:
        if HISTORY_FILE.exists():
            data = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return data
    except (json.JSONDecodeError, OSError):
        pass
    return []


# ── Exception and cancellation ──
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


# ── FFmpeg and files ──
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


def embed_cover_audio(audio_path, cover_path, ffmpeg_path=None, normalize=False, metadata=None):
    """Adds cover as ID3 attachment and optionally normalizes loudness via ffmpeg.

    Writes to the system temp directory to avoid write failures on network/external drives.
    """
    import tempfile

    audio_path = Path(audio_path)
    ffmpeg_bin = ffmpeg_path or "ffmpeg"
    tmp_dir = Path(tempfile.gettempdir())
    tmp_path = tmp_dir / f"{audio_path.stem}_cover.mp3"
    cmd = [ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error"]
    cmd += ["-i", str(audio_path)]
    if cover_path and cover_path.exists():
        cmd += ["-i", str(cover_path)]
        cmd += ["-map", "0:a", "-map", "1:v"]
    else:
        cmd += ["-map", "0:a"]
    cmd += ["-c:a", "libmp3lame", "-q:a", "0"]
    if normalize:
        cmd += ["-af", "loudnorm=I=-16:LRA=11:TP=-1.5"]
    cmd += build_metadata_args(metadata or {})
    if cover_path and cover_path.exists():
        cmd += ["-c:v", "copy", "-id3v2_version", "3"]
        cmd += ['-metadata:s:v', "title=\"Album cover\""]
        cmd += ['-metadata:s:v', "comment=\"Cover (front)\""]
    cmd += ["-id3v2_version", "3"]
    cmd += [str(tmp_path)]
    try:
        result = subprocess.run(cmd, **_no_window_kwargs(), capture_output=True, text=True)
    except FileNotFoundError:
        die(f"ffmpeg nie został znaleziony: {ffmpeg_bin}")
    if result.returncode != 0:
        err = result.stderr.strip() or result.stdout.strip() or f"kod {result.returncode}"
        raise subprocess.CalledProcessError(
            result.returncode, cmd, output=result.stdout, stderr=err
        )
    if tmp_path.exists():
        try:
            shutil.move(str(tmp_path), str(audio_path))
        except OSError as e:
            try:
                tmp_path.replace(audio_path)
            except OSError:
                raise subprocess.CalledProcessError(
                    1, cmd, stderr=f"Nie można zastąpić pliku {audio_path}: {e}"
                )
    if tmp_path.exists():
        try:
            tmp_path.unlink()
        except OSError:
            pass


def embed_metadata_only(path, metadata, ffmpeg_path=None):
    """Adds/updates ID3 metadata in an existing MP3/MP4 file without re-encoding audio.

    Writes to the system temp directory (not next to the source file) to avoid
    write failures on network/external drives, then atomically moves into place.
    """
    import tempfile

    path = Path(path)
    ffmpeg_bin = ffmpeg_path or "ffmpeg"
    tmp_dir = Path(tempfile.gettempdir())
    tmp_path = tmp_dir / f"{path.stem}_meta{path.suffix}"
    cmd = [ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error"]
    cmd += ["-i", str(path)]
    cmd += ["-c", "copy"]
    cmd += build_metadata_args(metadata or {})
    cmd += ["-id3v2_version", "3"]
    cmd += [str(tmp_path)]
    try:
        result = subprocess.run(cmd, **_no_window_kwargs(), capture_output=True, text=True)
    except FileNotFoundError:
        die(f"ffmpeg nie został znaleziony: {ffmpeg_bin}")
    if result.returncode != 0:
        err = result.stderr.strip() or result.stdout.strip() or f"kod {result.returncode}"
        raise subprocess.CalledProcessError(
            result.returncode, cmd, output=result.stdout, stderr=err
        )
    if tmp_path.exists():
        try:
            shutil.move(str(tmp_path), str(path))
        except OSError as e:
            # Fallback: try replace if move fails (e.g. cross-device on some systems)
            try:
                tmp_path.replace(path)
            except OSError:
                raise subprocess.CalledProcessError(
                    1, cmd, stderr=f"Nie można zastąpić pliku {path}: {e}"
                )
    # Clean up any leftover temp file
    if tmp_path.exists():
        try:
            tmp_path.unlink()
        except OSError:
            pass


def retag_file(path, metadata, ffmpeg_path=None, cover_path=None, normalize=False):
    """Assigns/updates metadata and optionally cover in an existing MP3/MP4 file without re-downloading.

    All temp files are written to the system temp directory to avoid write failures
    on network/external drives.
    """
    import tempfile

    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"Plik nie istnieje: {path}")
    ffmpeg_bin = ffmpeg_path or "ffmpeg"
    tmp_dir = Path(tempfile.gettempdir())

    # 1) ID3 metadata without re-encoding
    embed_metadata_only(path, metadata, ffmpeg_path=ffmpeg_path)

    # 2) Optional loudness normalization (requires audio re-encoding)
    if normalize:
        tmp_path = tmp_dir / f"{path.stem}_norm{path.suffix}"
        cmd = [
            ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error",
            "-i", str(path),
            "-c:a", "libmp3lame", "-q:a", "0",
            "-af", "loudnorm=I=-16:LRA=11:TP=-1.5",
            "-id3v2_version", "3",
        ]
        cmd += build_metadata_args(metadata or {})
        cmd += [str(tmp_path)]
        try:
            result = subprocess.run(cmd, **_no_window_kwargs(), capture_output=True, text=True)
        except FileNotFoundError:
            die(f"ffmpeg nie został znaleziony: {ffmpeg_bin}")
        if result.returncode != 0:
            err = result.stderr.strip() or result.stdout.strip() or f"kod {result.returncode}"
            raise subprocess.CalledProcessError(
                result.returncode, cmd, output=result.stdout, stderr=err
            )
        if tmp_path.exists():
            try:
                shutil.move(str(tmp_path), str(path))
            except OSError as e:
                try:
                    tmp_path.replace(path)
                except OSError:
                    raise subprocess.CalledProcessError(
                        1, cmd, stderr=f"Nie można zastąpić pliku {path}: {e}"
                    )
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass

    # 3) Optional cover (requires video stream re-encoding)
    if cover_path and Path(cover_path).exists():
        tmp_path = tmp_dir / f"{path.stem}_cover{path.suffix}"
        cmd = [
            ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error",
            "-i", str(path),
            "-i", str(cover_path),
            "-map", "0:a", "-map", "1:v",
            "-c:a", "libmp3lame", "-q:a", "0",
            "-c:v", "copy",
            "-id3v2_version", "3",
            '-metadata:s:v', "title=\"Album cover\"",
            '-metadata:s:v', "comment=\"Cover (front)\"",
        ]
        cmd += build_metadata_args(metadata or {})
        cmd += [str(tmp_path)]
        try:
            result = subprocess.run(cmd, **_no_window_kwargs(), capture_output=True, text=True)
        except FileNotFoundError:
            die(f"ffmpeg nie został znaleziony: {ffmpeg_bin}")
        if result.returncode != 0:
            err = result.stderr.strip() or result.stdout.strip() or f"kod {result.returncode}"
            raise subprocess.CalledProcessError(
                result.returncode, cmd, output=result.stdout, stderr=err
            )
        if tmp_path.exists():
            try:
                shutil.move(str(tmp_path), str(path))
            except OSError as e:
                try:
                    tmp_path.replace(path)
                except OSError:
                    raise subprocess.CalledProcessError(
                        1, cmd, stderr=f"Nie można zastąpić pliku {path}: {e}"
                    )
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass

    return path


def cut_with_ffmpeg(full_path, segments, out_dir, ffmpeg_path=None, cover_path=None, normalize=False, metadata=None):
    total = len(segments)
    ffmpeg_bin = ffmpeg_path or "ffmpeg"
    for i, (start, title) in enumerate(segments):
        _check_cancelled()
        out_name = f"{i + 1:02d} - {safe_name(title)}.mp3"
        print(f"[item] {i + 1}/{total}  {out_name}", flush=True)
        out_path = out_dir / out_name
        cmd = [ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error"]
        cmd += ["-i", str(full_path)]
        if cover_path and cover_path.exists():
            cmd += ["-i", str(cover_path)]
            cmd += ["-map", "0:a", "-map", "1:v"]
        else:
            cmd += ["-map", "0:a"]
        cmd += ["-ss", str(start)]
        if i + 1 < total:
            cmd += ["-to", str(segments[i + 1][0])]
        cmd += [
            "-c:a", "libmp3lame", "-q:a", "0",
        ]
        if normalize:
            cmd += ["-af", "loudnorm=I=-16:LRA=11:TP=-1.5"]
        # Każdy rozdział dostaje własny tytuł w tagach ID3
        segment_metadata = dict(metadata or {})
        segment_metadata["title"] = title
        cmd += build_metadata_args(segment_metadata)
        if cover_path and cover_path.exists():
            cmd += ["-c:v", "copy", "-id3v2_version", "3"]
            cmd += ['-metadata:s:v', "title=\"Album cover\""]
            cmd += ['-metadata:s:v', "comment=\"Cover (front)\""]
        cmd += ["-id3v2_version", "3"]
        cmd += [str(out_path)]
        subprocess.run(cmd, check=True, **_no_window_kwargs())


# ── Spotify (called by handle_spotify in this module) ──
def download_spotify_with_spotdl(url, out_root, spotdl_cmd):
    """Downloads a Spotify resource using the external spotdl tool."""
    print(f"Spotify: uruchamiam spotdl dla {url}", flush=True)
    cmd = [*spotdl_cmd, "download", url, "--output", str(out_root), "--format", "mp3"]
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"

    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
        env=env,
        **_no_window_kwargs(),
    )
    for line in iter(proc.stdout.readline, ""):
        if _is_cancelled():
            proc.terminate()
            proc.wait()
            raise DownloadCancelled("Anulowano przez użytkownika.")
        if line:
            print(line.rstrip("\r\n"), flush=True)
    rc = proc.wait()
    if rc != 0:
        die(f"spotdl zakończył działanie z kodem błędu {rc}.")
    print(f"Gotowe: pobrano ze Spotify do {out_root}", flush=True)


def download_spotify_track_fallback(url, out_root, ffmpeg_path=None, media_format="mp3", metadata=None, proxy=None, user_agent=None, cookies_from_browser=None, cookiefile=None):
    """Downloads a single Spotify track via YouTube search (without spotdl)."""
    print("Spotify: brak spotdl — używam wbudowanego wyszukiwania na YouTube…", flush=True)
    artist, title, resolved_url = fetch_spotify_track_metadata(url)
    resource_type = get_spotify_resource_type(resolved_url)
    if resource_type not in {"track", "unknown"}:
        die(
            f"Wykryto zasób Spotify typu '{resource_type}'. "
            "Pobieranie całych playlist i albumów wymaga instalacji spotdl (`pip install spotdl`)."
        )
    if not title:
        die("Nie udało się odczytać tytułu utworu ze Spotify. Sprawdź link lub zainstaluj `pip install spotdl`.")

    query = f"{artist} - {title}" if artist else title
    print(f"Wykryto utwór Spotify: {query}", flush=True)

    out_tmpl = str(out_root / f"{safe_name(query)}.%(ext)s")
    opts = _build_ydl_opts(
        out_tmpl,
        media_format=media_format,
        ffmpeg_path=ffmpeg_path,
        noplaylist=True,
        metadata=metadata,
        proxy=proxy,
        user_agent=user_agent,
        cookies_from_browser=cookies_from_browser,
        cookiefile=cookiefile,
    )
    opts["progress_hooks"] = [progress_hook]
    opts["postprocessor_hooks"] = [postprocessor_hook]
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.download([f"ytsearch1:{query}"])
    except DownloadError as e:
        die(f"Nie udało się pobrać utworu '{query}' z YouTube: {e}")
    label = media_format.upper()
    print(f"Gotowe: zapisano utwór ze Spotify jako {label} w {out_root}", flush=True)


def handle_spotify(url, out_root, ffmpeg_path=None, media_format="mp3", metadata=None, proxy=None, user_agent=None, cookies_from_browser=None, cookiefile=None):
    """Hybrid handling of Spotify links: spotdl (if available) or ytsearch1 fallback."""
    spotdl_cmd = find_spotdl_command()
    if spotdl_cmd and _is_audio_format(media_format):
        download_spotify_with_spotdl(url, out_root, spotdl_cmd)
        return
    if spotdl_cmd and _is_video_format(media_format):
        print("UWAGA: spotdl obsługuje tylko audio; dla wideo używam wyszukiwania na YouTube.", flush=True)

    resource_type = get_spotify_resource_type(url)
    if resource_type in {"playlist", "album", "artist"}:
        die(
            f"Pobieranie zasobu Spotify typu '{resource_type}' wymaga narzędzia spotdl (tylko tryb MP3).\n"
            "Zainstaluj je poleceniem: pip install spotdl"
        )

    download_spotify_track_fallback(
        url, out_root, ffmpeg_path=ffmpeg_path, media_format=media_format,
        metadata=metadata, proxy=proxy, user_agent=user_agent,
        cookies_from_browser=cookies_from_browser,
        cookiefile=cookiefile,
    )


# ── yt-dlp options ──
def download_single_audio(url, out_tmpl, extra=None, ffmpeg_path=None, embed_thumbnail=False, metadata=None, proxy=None, user_agent=None, cookies_from_browser=None, cookiefile=None):
    opts = {
        "format": "bestaudio/best",
        "outtmpl": out_tmpl,
        "quiet": True,
        "no_warnings": False,
        "logger": _YdlLogger(),
        "noplaylist": True,
        "progress_hooks": [progress_hook],
        "postprocessor_hooks": [postprocessor_hook],
    }
    if extra:
        opts.update(extra)
    if ffmpeg_path:
        opts["ffmpeg_location"] = ffmpeg_path
    if proxy:
        opts["proxy"] = proxy
    if user_agent:
        opts["http_headers"] = {"User-Agent": user_agent}
    if cookies_from_browser:
        opts["cookiesfrombrowser"] = (cookies_from_browser,)
    if cookiefile:
        opts["cookiefile"] = cookiefile
    if embed_thumbnail:
        opts["writethumbnail"] = True
        opts.setdefault("postprocessors", []).append({"key": "EmbedThumbnail"})
    opts["progress_hooks"] = [progress_hook]
    with yt_dlp.YoutubeDL(opts) as ydl:
        ydl.download([url])


def _unique_output_path(out_root, stem, ext):
    """Returns a unique file path in out_root without overwriting existing recordings."""
    candidate = out_root / f"{stem}.{ext}"
    if not candidate.exists():
        return candidate
    idx = 1
    while True:
        candidate = out_root / f"{stem} ({idx}).{ext}"
        if not candidate.exists():
            return candidate
        idx += 1


def parse_m3u8_segments(playlist_text, base_url):
    """Parses an HLS playlist (.m3u8) and returns (init_url, [(seg_url, is_ad), ...])."""
    init_url = None
    segments = []
    in_ad = False
    ad_remaining = None
    next_is_ad = False
    current_dur = 0.0

    for raw_line in (playlist_text or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("#EXT-X-MAP:"):
            m = re.search(r'URI="([^"]+)"', line)
            if m and init_url is None:
                init_url = urllib.parse.urljoin(base_url, m.group(1))
            continue
        if line.startswith("#EXT-X-DATERANGE:"):
            low = line.lower()
            if "twitch-stitched-ad" in low or "stitched-ad" in low:
                in_ad = True
                dur_m = re.search(r"DURATION=([0-9.]+)", line, re.IGNORECASE)
                ad_remaining = float(dur_m.group(1)) if dur_m else None
            elif "twitch-live" in low:
                in_ad = False
                ad_remaining = None
            continue
        if line.startswith("#EXT-X-DISCONTINUITY"):
            if in_ad and ad_remaining is None:
                in_ad = False
            continue
        if line.startswith("#EXTINF:"):
            body = line[len("#EXTINF:"):]
            dur_str, _, title_part = body.partition(",")
            try:
                current_dur = float(dur_str)
            except ValueError:
                current_dur = 0.0
            title_low = title_part.strip().lower()
            if "stitched-ad" in title_low:
                next_is_ad = True
            elif title_low == "live":
                in_ad = False
                ad_remaining = None
                next_is_ad = False
            else:
                next_is_ad = in_ad
                if in_ad and ad_remaining is not None:
                    ad_remaining -= current_dur
                    if ad_remaining <= 0.01:
                        in_ad = False
                        ad_remaining = None
            continue
        if line.startswith("#"):
            continue

        seg_url = urllib.parse.urljoin(base_url, line)
        segments.append((seg_url, next_is_ad))
        next_is_ad = False

    return init_url, segments


def record_twitch_live_no_ads(stream_url, out_path, ffmpeg_bin, media_format="mp3"):
    """Records a Twitch LIVE stream, skipping twitch-stitched-ad ad segments."""
    cmd = [ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error", "-i", "pipe:0"]
    if _is_video_format(media_format):
        cmd += ["-c", "copy", "-movflags", "+faststart", str(out_path)]
    else:
        cmd += ["-vn", "-c:a", "libmp3lame", "-q:a", "0", str(out_path)]

    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        **_no_window_kwargs(),
    )

    headers = {"User-Agent": "Mozilla/5.0"}
    seen = deque(maxlen=600)
    init_sent = False
    total_bytes = 0
    last_print = 0.0
    last_bytes = 0
    ad_notified = False
    cancelled = False

    try:
        while proc.poll() is None:
            if _is_cancelled():
                cancelled = True
                break
            try:
                req = urllib.request.Request(stream_url, headers=headers)
                with urllib.request.urlopen(req, timeout=10) as resp:
                    playlist_text = resp.read().decode("utf-8", errors="replace")
            except (urllib.error.URLError, OSError):
                time.sleep(1.0)
                continue

            init_url, segments = parse_m3u8_segments(playlist_text, stream_url)
            if init_url and not init_sent:
                try:
                    with urllib.request.urlopen(urllib.request.Request(init_url, headers=headers), timeout=10) as r:
                        data = r.read()
                    if proc.stdin and data:
                        proc.stdin.write(data)
                        proc.stdin.flush()
                        total_bytes += len(data)
                    init_sent = True
                except (urllib.error.URLError, OSError):
                    pass

            for seg_url, is_ad in segments:
                if _is_cancelled():
                    cancelled = True
                    break
                if seg_url in seen:
                    continue
                seen.append(seg_url)

                if is_ad:
                    if not ad_notified:
                        print("UWAGA: Pomijam blok reklamowy Twitcha…", flush=True)
                        ad_notified = True
                    continue

                if ad_notified:
                    print("Wznowiono nagrywanie po reklamie.", flush=True)
                    ad_notified = False

                try:
                    with urllib.request.urlopen(urllib.request.Request(seg_url, headers=headers), timeout=10) as r:
                        data = r.read()
                    if proc.stdin and data:
                        proc.stdin.write(data)
                        proc.stdin.flush()
                        total_bytes += len(data)
                except (urllib.error.URLError, OSError, BrokenPipeError):
                    continue

                now = time.time()
                if now - last_print >= 1.0:
                    dt = max(0.1, now - last_print) if last_print else 1.0
                    speed_mb = max(0, total_bytes - last_bytes) / dt / 1024 / 1024
                    last_print = now
                    last_bytes = total_bytes
                    downloaded_mb = total_bytes / 1024 / 1024
                    print(
                        f"[download] LIVE  {downloaded_mb:.2f}MiB at {speed_mb:.2f}MiB/s  {out_path.name}",
                        flush=True,
                    )

            if not cancelled:
                time.sleep(1.0)
    finally:
        try:
            if proc.stdin:
                proc.stdin.close()
        except OSError:
            pass
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()

    if out_path.exists() and out_path.stat().st_size > 0:
        print(f"Gotowe: nagranie LIVE (bez reklam) zapisano w {out_path}", flush=True)

    if cancelled:
        raise DownloadCancelled("Zatrzymano nagrywanie transmisji na żywo.")
    if proc.returncode not in (0, None):
        err_msg = ""
        if proc.stderr:
            err_msg = proc.stderr.read().decode("utf-8", errors="replace").strip()
        die(f"ffmpeg zakończył nagrywanie LIVE z kodem błędu {proc.returncode}: {err_msg}")
    return True


def record_live_stream(info, out_root, ffmpeg_path=None, media_format="mp3", source_url=""):
    """Records a LIVE stream directly via ffmpeg; Stop sends 'q' to cleanly close the file."""
    stream_url = info.get("url")
    if not stream_url:
        formats = [f for f in (info.get("formats") or []) if f.get("url")]
        if formats:
            stream_url = formats[-1]["url"]
    if not stream_url:
        return False

    ext = media_format
    title = safe_name(info.get("title") or info.get("uploader") or "live_stream")
    out_path = _unique_output_path(out_root, title, ext)
    ffmpeg_bin = ffmpeg_path or "ffmpeg"

    target_url = source_url or info.get("webpage_url") or ""
    if is_twitch_url(target_url):
        return record_twitch_live_no_ads(stream_url, out_path, ffmpeg_bin, media_format=media_format)

    cmd = [
        ffmpeg_bin,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-progress",
        "pipe:1",
        "-i",
        stream_url,
    ]
    if _is_video_format(media_format):
        cmd += ["-c", "copy", "-movflags", "+faststart", str(out_path)]
    else:
        cmd += ["-vn", "-c:a", "libmp3lame", "-q:a", "0", str(out_path)]

    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
        **_no_window_kwargs(),
    )

    state = {"total_size": 0, "last_print": 0.0, "last_bytes": 0}

    def _read_progress():
        if not proc.stdout:
            return
        for raw_line in iter(proc.stdout.readline, ""):
            line = raw_line.strip()
            if line.startswith("total_size="):
                try:
                    state["total_size"] = int(line.split("=", 1)[1])
                except ValueError:
                    pass
            elif line.startswith("progress="):
                now = time.time()
                if now - state["last_print"] >= 1.0:
                    total_bytes = state["total_size"]
                    dt = max(0.1, now - state["last_print"]) if state["last_print"] else 1.0
                    speed_mb = max(0, total_bytes - state["last_bytes"]) / dt / 1024 / 1024
                    state["last_print"] = now
                    state["last_bytes"] = total_bytes
                    downloaded_mb = total_bytes / 1024 / 1024
                    print(
                        f"[download] LIVE  {downloaded_mb:.2f}MiB at {speed_mb:.2f}MiB/s  {out_path.name}",
                        flush=True,
                    )

    reader = threading.Thread(target=_read_progress, daemon=True)
    reader.start()

    cancelled = False
    while proc.poll() is None:
        if _is_cancelled():
            cancelled = True
            try:
                if proc.stdin:
                    proc.stdin.write("q\n")
                    proc.stdin.flush()
            except OSError:
                pass
            try:
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
            break
        time.sleep(0.2)

    reader.join(timeout=2)

    if out_path.exists() and out_path.stat().st_size > 0:
        print(f"Gotowe: nagranie LIVE zapisano w {out_path}", flush=True)

    if cancelled:
        raise DownloadCancelled("Zatrzymano nagrywanie transmisji na żywo.")
    if proc.returncode not in (0, None):
        die(f"ffmpeg zakończył nagrywanie LIVE z kodem błędu {proc.returncode}.")
    return True


# ── Single video / playlist / Spotify handling ──
def handle_single_video(url, info, out_root, ffmpeg_path=None, media_format="mp3", embed_thumbnail=False, normalize=False, metadata=None, proxy=None, user_agent=None, job_context=None, cookies_from_browser=None, cookiefile=None):
    ctx = job_context or JobContext()
    title = info.get("title") or "film"
    chapters = info.get("chapters") or []
    description = info.get("description") or ""

    info_metadata = extract_metadata_from_info(info)
    metadata = merge_metadata(info_metadata, metadata)

    cover_path = None
    if embed_thumbnail and _is_audio_format(media_format):
        cover_path = download_thumbnail(info, out_root, ffmpeg_path=ffmpeg_path)

    if chapters:
        movie_dir = out_root / safe_name(title)
        movie_dir.mkdir(parents=True, exist_ok=True)
        opts = _build_ydl_opts(
            str(movie_dir / "%(title)s.%(ext)s"),
            media_format=media_format,
            ffmpeg_path=ffmpeg_path,
            split_chapters=True,
            noplaylist=True,
            metadata=metadata,
            proxy=proxy,
            user_agent=user_agent,
            cookies_from_browser=cookies_from_browser,
        )
        opts["progress_hooks"] = [lambda d: progress_hook(d, job_context=ctx)]
        opts["postprocessor_hooks"] = [lambda d: postprocessor_hook(d, job_context=ctx)]
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.download([url])
        # Rozdziały mają już własne tytuły w nazwach plików – osadź je też w tagach ID3
        chapter_files = sorted(movie_dir.glob("*.mp3"), key=lambda p: p.stat().st_mtime)
        for idx, chap_file in enumerate(chapter_files, 1):
            chap_title = chap_file.stem
            # Usuń wiodący numer "01 - " z nazwy pliku, jeśli vorhanden
            chap_title_clean = re.sub(r"^\d+\s*[-–]\s*", "", chap_title).strip()
            chap_metadata = dict(metadata or {})
            chap_metadata["title"] = chap_title_clean
            chap_metadata["track"] = str(idx)
            try:
                embed_metadata_only(chap_file, chap_metadata, ffmpeg_path=ffmpeg_path)
                print(f"[meta] Osadzono metadane w {chap_file.name}", flush=True)
            except subprocess.CalledProcessError as e:
                print(f"UWAGA: Nie udało się osadzić metadanych w {chap_file.name}: {e}", flush=True)
        print(f"Gotowe: rozdziały zapisano do {movie_dir}")
        return

    segments = parse_description_timestamps(description) if _is_audio_format(media_format) else []
    if len(segments) >= 2:
        movie_dir = out_root / safe_name(title)
        movie_dir.mkdir(parents=True, exist_ok=True)
        tmp_root = out_root / TEMP_SUBDIR
        tmp_root.mkdir(parents=True, exist_ok=True)

        video_id = info.get("id") or "audio"
        tmpl = str(tmp_root / f"full_{video_id}.%(ext)s")
        download_single_audio(url, tmpl, ffmpeg_path=ffmpeg_path, metadata=metadata, proxy=proxy, user_agent=user_agent, cookies_from_browser=cookies_from_browser, cookiefile=cookiefile)

        candidates = list(tmp_root.glob(f"full_{video_id}.*"))
        if not candidates:
            die(f"Nie znaleziono pobranego pliku tymczasowego w {tmp_root}")
        full_path = candidates[0]

        try:
            cut_with_ffmpeg(full_path, segments, movie_dir, ffmpeg_path=ffmpeg_path, cover_path=cover_path, normalize=normalize, metadata=metadata, proxy=proxy, user_agent=user_agent)
        finally:
            try:
                full_path.unlink(missing_ok=True)
            except OSError:
                pass
        print(f"Gotowe: utwory z opisów zapisano do {movie_dir}")
    else:
        opts = _build_ydl_opts(
            str(out_root / "%(title)s.%(ext)s"),
            media_format=media_format,
            ffmpeg_path=ffmpeg_path,
            embed_thumbnail=embed_thumbnail,
            noplaylist=True,
            metadata=metadata,
            proxy=proxy,
            user_agent=user_agent,
            cookies_from_browser=cookies_from_browser,
            cookiefile=cookiefile,
        )
        opts["progress_hooks"] = [lambda d: progress_hook(d, job_context=ctx)]
        opts["postprocessor_hooks"] = [lambda d: postprocessor_hook(d, job_context=ctx)]
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.download([url])
        label = media_format.upper()
        print(f"Gotowe: pojedynczy plik {label} zapisano w {out_root}")

        if _is_audio_format(media_format):
            mp3_files = sorted(out_root.glob(f"*.{media_format}"), key=lambda p: p.stat().st_mtime, reverse=True)
            if mp3_files:
                latest_mp3 = mp3_files[0]
                try:
                    if cover_path and cover_path.exists():
                        embed_cover_audio(latest_mp3, cover_path, ffmpeg_path=ffmpeg_path, normalize=normalize, metadata=metadata)
                        print(f"[cover] Osadzono okładkę i metadane w {latest_mp3.name}", flush=True)
                    elif metadata:
                        embed_metadata_only(latest_mp3, metadata, ffmpeg_path=ffmpeg_path)
                        print(f"[meta] Osadzono metadane w {latest_mp3.name}", flush=True)
                except subprocess.CalledProcessError as e:
                    print(f"UWAGA: Nie udało się osadzić metadanych/okładki: {e}", flush=True)


def _apply_metadata_to_folder(folder, metadata, ffmpeg_path=None):
    """Applies metadata to all MP3 files in a folder (without re-encoding)."""
    if not metadata:
        return
    mp3_files = sorted(folder.glob("*.mp3"), key=lambda p: p.stat().st_mtime, reverse=True)
    for mp3_file in mp3_files:
        try:
            embed_metadata_only(mp3_file, metadata, ffmpeg_path=ffmpeg_path)
            print(f"[meta] Osadzono metadane w {mp3_file.name}", flush=True)
        except subprocess.CalledProcessError as e:
            print(f"UWAGA: Nie udało się osadzić metadanych w {mp3_file.name}: {e}", flush=True)


def _make_entry_progress_hook(playlist_index, total, cancel_event=None):
    """Zwraca progress_hook z wstrzykniętym playlist_index i n_entries dla jednego wpisu playlisty."""

    def hook(d):
        info = d.get("info_dict") or {}
        info["playlist_index"] = playlist_index
        info["n_entries"] = total
        progress_hook(d, cancel_event=cancel_event)

    return hook


def _download_playlist_entry(
    entry_url,
    entry,
    idx,
    total,
    playlist_dir,
    ffmpeg_path,
    media_format,
    embed_thumbnail,
    normalize,
    metadata,
    cover_path,
    proxy,
    user_agent,
    job_context=None,
    cookies_from_browser=None,
    cookiefile=None,
):
    """Pobiera jeden utwór z playlisty i osadza metadane / okładkę (własny wątek)."""
    ctx = job_context or JobContext()
    if ctx.cancel_event.is_set():
        raise DownloadCancelled("Anulowano przez użytkownika.")

    playlist_title = metadata.get("album", "playlist") if metadata else "playlist"

    entry_title = entry.get("title") or ""
    entry_metadata = dict(metadata or {})
    entry_metadata["album"] = playlist_title
    entry_metadata["track"] = str(idx + 1)

    entry_artist = ""
    if " - " in entry_title:
        parts = entry_title.split(" - ", 1)
        entry_artist = parts[0].strip()
        entry_title = parts[1].strip()
    entry_metadata["title"] = entry_title
    entry_metadata["artist"] = entry_artist or entry_metadata.get("artist", "")

    out_tmpl = str(playlist_dir / f"{idx + 1:02d} - %(title)s.%(ext)s")
    opts = _build_ydl_opts(
        out_tmpl,
        media_format=media_format,
        ffmpeg_path=ffmpeg_path,
        embed_thumbnail=embed_thumbnail,
        noplaylist=True,
        metadata=entry_metadata,
        proxy=proxy,
        user_agent=user_agent,
        cookies_from_browser=cookies_from_browser,
        cookiefile=cookiefile,
    )
    opts["progress_hooks"] = [
        lambda d: progress_hook(d, job_context=ctx)
    ]
    opts["postprocessor_hooks"] = [
        lambda d: postprocessor_hook(d, job_context=ctx)
    ]

    with yt_dlp.YoutubeDL(opts) as ydl:
        ydl.download([entry_url])

    # Znajdź pobrany plik po unikalnym prefiksie indeksu (bez kolizji między wątkami)
    prefix = f"{idx + 1:02d} - "
    matching = sorted(
        [p for p in playlist_dir.iterdir() if p.name.startswith(prefix) and p.is_file()],
        key=lambda p: p.stat().st_mtime,
    )
    if not matching:
        print(f"UWAGA: Nie znaleziono pobranego pliku dla utworu {idx + 1}/{total}", flush=True)
        return

    downloaded_file = matching[-1]

    try:
        if cover_path and cover_path.exists() and _is_audio_format(media_format):
            embed_cover_audio(
                downloaded_file,
                cover_path,
                ffmpeg_path=ffmpeg_path,
                normalize=normalize,
                metadata=entry_metadata,
            )
            print(f"[cover] Osadzono okładkę i metadane w {downloaded_file.name}", flush=True)
        elif entry_metadata:
            embed_metadata_only(downloaded_file, entry_metadata, ffmpeg_path=ffmpeg_path)
            print(f"[meta] Osadzono metadane w {downloaded_file.name}", flush=True)
    except subprocess.CalledProcessError as e:
        print(f"UWAGA: Nie udało się osadzić metadanych w {downloaded_file.name}: {e}", flush=True)


def _handle_playlist_sequential(
    url,
    entries,
    playlist_dir,
    ffmpeg_path=None,
    media_format="mp3",
    embed_thumbnail=False,
    normalize=False,
    metadata=None,
    cover_path=None,
    proxy=None,
    user_agent=None,
    job_context=None,
    cookies_from_browser=None,
    cookiefile=None,
):
    """Sekwencyjne pobieranie playlisty (zachowanie historyczne, max_workers=1)."""
    ctx = job_context or JobContext()
    count = len(entries)
    ctx.current_playlist_total = count or None
    ctx.last_item_reported = None

    opts = _build_ydl_opts(
        str(playlist_dir / "%(playlist_index)02d - %(title)s.%(ext)s"),
        media_format=media_format,
        ffmpeg_path=ffmpeg_path,
        embed_thumbnail=embed_thumbnail,
        noplaylist=False,
        ignoreerrors=True,
        metadata=metadata,
        proxy=proxy,
        user_agent=user_agent,
        cookies_from_browser=cookies_from_browser,
        cookiefile=cookiefile,
    )
    opts["progress_hooks"] = [lambda d: progress_hook(d, job_context=ctx)]
    opts["postprocessor_hooks"] = [lambda d: postprocessor_hook(d, job_context=ctx)]
    with yt_dlp.YoutubeDL(opts) as ydl:
        ydl.download([url])

    # Osadź metadane per utwór
    playlist_files = sorted(playlist_dir.glob(f"*.{media_format}"), key=lambda p: p.stat().st_mtime)
    for idx, mp3_file in enumerate(playlist_files):
        entry = entries[idx] if idx < len(entries) else {}
        entry_title = entry.get("title") or ""
        if not entry_title:
            entry_title = re.sub(r"^\d+\s*[-–]\s*", "", mp3_file.stem).strip()
        entry_artist = ""
        if " - " in entry_title:
            parts = entry_title.split(" - ", 1)
            entry_artist = parts[0].strip()
            entry_title = parts[1].strip()
        track_metadata = dict(metadata or {})
        track_metadata["title"] = entry_title
        track_metadata["artist"] = entry_artist or track_metadata.get("artist", "")
        track_metadata["album"] = metadata.get("album", "") if metadata else ""
        track_metadata["track"] = str(idx + 1)
        try:
            if cover_path and cover_path.exists() and _is_audio_format(media_format):
                embed_cover_audio(
                    mp3_file, cover_path, ffmpeg_path=ffmpeg_path,
                    normalize=normalize, metadata=track_metadata,
                )
                print(f"[cover] Osadzono okładkę i metadane w {mp3_file.name}", flush=True)
            elif track_metadata:
                embed_metadata_only(mp3_file, track_metadata, ffmpeg_path=ffmpeg_path)
                print(f"[meta] Osadzono metadane w {mp3_file.name}", flush=True)
        except subprocess.CalledProcessError as e:
            print(f"UWAGA: Nie udało się osadzić metadanych w {mp3_file.name}: {e}", flush=True)


def _handle_playlist_parallel(
    url,
    entries,
    playlist_dir,
    ffmpeg_path=None,
    media_format="mp3",
    embed_thumbnail=False,
    normalize=False,
    metadata=None,
    cover_path=None,
    proxy=None,
    user_agent=None,
    max_workers=4,
    job_context=None,
    cookies_from_browser=None,
    cookiefile=None,
):
    """Równoległe pobieranie wpisów playlisty przez ThreadPoolExecutor."""
    ctx = job_context or JobContext()
    total = len(entries)
    ctx.current_playlist_total = total or None
    ctx.last_item_reported = None

    futures = {}
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        for idx, entry in enumerate(entries):
            if ctx.cancel_event.is_set():
                break
            entry_url = entry.get("url") or entry.get("webpage_url")
            if not entry_url:
                continue
            future = executor.submit(
                _download_playlist_entry,
                entry_url,
                entry,
                idx,
                total,
                playlist_dir,
                ffmpeg_path,
                media_format,
                embed_thumbnail,
                normalize,
                metadata,
                cover_path,
                proxy,
                user_agent,
                job_context=ctx,
                cookies_from_browser=cookies_from_browser,
                cookiefile=cookiefile,
            )
            futures[future] = idx

        for future in as_completed(futures):
            idx = futures[future]
            if ctx.cancel_event.is_set():
                future.cancel()
                continue
            try:
                future.result(timeout=60)
            except DownloadCancelled:
                print(f"UWAGA: Utwór {idx + 1}/{total} anulowany.", flush=True)
            except TimeoutError:
                print(f"UWAGA: Utwór {idx + 1}/{total} przekroczył limit czasu (1 min).", flush=True)
            except Exception as e:
                # Jeden błąd utworu nie przerywa całej playlisty
                print(f"UWAGA: Błąd utworu {idx + 1}/{total}: {e}", flush=True)


def handle_playlist(
    url,
    info,
    out_root,
    ffmpeg_path=None,
    media_format="mp3",
    embed_thumbnail=False,
    normalize=False,
    metadata=None,
    proxy=None,
    user_agent=None,
    max_workers=1,
    cancel_event=None,
    job_context=None,
    cookies_from_browser=None,
    cookiefile=None,
):
    ctx = job_context or JobContext(cancel_event)
    playlist_title = info.get("title") or "playlist"
    entries = list(info.get("entries") or [])
    count = info.get("playlist_count") or len(entries)
    ctx.current_playlist_total = count or None
    ctx.last_item_reported = None
    print(f"Wykryto playlistę: {playlist_title} ({count} pozycji)", flush=True)

    playlist_dir = out_root / safe_name(playlist_title)
    playlist_dir.mkdir(parents=True, exist_ok=True)

    info_metadata = extract_metadata_from_info(info)
    metadata = merge_metadata(info_metadata, metadata)

    cover_path = None
    if embed_thumbnail and _is_audio_format(media_format):
        cover_path = download_thumbnail(info, playlist_dir, ffmpeg_path=ffmpeg_path)

    if max_workers > 1 and len(entries) > 1:
        _handle_playlist_parallel(
            url,
            entries,
            playlist_dir,
            ffmpeg_path=ffmpeg_path,
            media_format=media_format,
            embed_thumbnail=embed_thumbnail,
            normalize=normalize,
            metadata=metadata,
            cover_path=cover_path,
            proxy=proxy,
            user_agent=user_agent,
            max_workers=max_workers,
            job_context=ctx,
            cookies_from_browser=cookies_from_browser,
            cookiefile=cookiefile,
        )
    else:
        _handle_playlist_sequential(
            url,
            entries,
            playlist_dir,
            ffmpeg_path=ffmpeg_path,
            media_format=media_format,
            embed_thumbnail=embed_thumbnail,
            normalize=normalize,
            metadata=metadata,
            cover_path=cover_path,
            proxy=proxy,
            user_agent=user_agent,
            job_context=ctx,
            cookies_from_browser=cookies_from_browser,
            cookiefile=cookiefile,
        )

    print(f"Gotowe: playlista zapisana do {playlist_dir}", flush=True)


# ── Main download logic ──
def run_download(url, out_dir=None, playlist_mode="auto", media_format="mp3", cancel_event=None, embed_thumbnail=False, normalize=False, metadata=None, proxy=None, user_agent=None, skip_existing=False, force=False, retag=False, max_workers=1, cookies_from_browser=None, cookiefile=None):
    """Main download logic — used both by CLI and embedded in GUI."""
    # Per-task context replacing global cancel/progress state.
    ctx = JobContext(cancel_event)
    media_format = str(media_format or "mp3").lower()
    if out_dir is None:
        out_dir = DEFAULT_OUT
    try:
        ctx.check_cancelled()
        if cookies_from_browser and not _BROWSER_COOKIE3_AVAILABLE:
            die(
                "Obsługa ciasteczek z przeglądarki wymaga pakietu browser-cookie3.\n"
                "Zainstaluj go poleceniem: pip install browser-cookie3"
            )
        ffmpeg_path = ensure_ffmpeg()

        url = (url or "").strip()
        if not url:
            die("Nie podano URL.")

        out_root = Path(out_dir)
        try:
            out_root.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            die(f"Nie można utworzyć katalogu {out_root}: {e}")

        # --- Retag existing file mode ---
        if retag:
            metadata = merge_metadata(extract_metadata_from_info({"title": url}), metadata or {})
            retag_file(url, metadata, ffmpeg_path=ffmpeg_path)
            print(f"Gotowe: zretagowano plik {url}")
            append_history({
                "url": url,
                "title": metadata.get("title", ""),
                "artist": metadata.get("artist", ""),
                "format": media_format,
                "status": "retagged",
                "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
            })
            return

        # --- Duplicate check ---
        if skip_existing and not force:
            info_quick = {}
            try:
                ydl_info_opts = {
                    "quiet": True,
                    "no_warnings": False,
                    "logger": _YdlLogger(),
                    "noplaylist": noplaylist,
                }
                if proxy:
                    ydl_info_opts["proxy"] = proxy
                if user_agent:
                    ydl_info_opts["http_headers"] = {"User-Agent": user_agent}
                if cookiefile:
                    ydl_info_opts["cookiefile"] = cookiefile
                if cookies_from_browser:
                    ydl_info_opts["cookiesfrombrowser"] = (cookies_from_browser,)
                with yt_dlp.YoutubeDL(ydl_info_opts) as ydl:
                    info_quick = ydl.extract_info(url, download=False)
            except Exception:
                info_quick = {}
            if info_quick and is_duplicate(out_root, info_quick.get("title", ""), info_quick.get("artist", "")):
                print(f"Pominięto duplikat: {info_quick.get('title', url)}", flush=True)
                append_history({
                    "url": url,
                    "title": info_quick.get("title", ""),
                    "artist": info_quick.get("artist", ""),
                    "format": media_format,
                    "status": "skipped_duplicate",
                    "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
                })
                return

        if is_spotify_url(url):
            handle_spotify(url, out_root, ffmpeg_path, media_format=media_format, metadata=metadata, proxy=proxy, user_agent=user_agent, cookies_from_browser=cookies_from_browser, cookiefile=cookiefile)
            return

        # Zawsze noplaylist=True w extract_info, żeby nie wywoływać blokady IP
        # na serwisach takich jak Reddit dla pojedynczych wpisów. Decyzja czy
        # to playlista czy pojedynczy wpis podejmowana jest po extract_info na
        # podstawie _type / entries w info.
        noplaylist = True

        print(f"Analizuję URL: {url}", flush=True)
        ydl_info_opts = {
            "quiet": True,
            "no_warnings": False,
            "noplaylist": noplaylist,
        }
        if proxy:
            ydl_info_opts["proxy"] = proxy
        if cookiefile:
            ydl_info_opts["cookiefile"] = cookiefile
        if cookies_from_browser:
            ydl_info_opts["cookiesfrombrowser"] = (cookies_from_browser,)
        if user_agent:
            ydl_info_opts["http_headers"] = {"User-Agent": user_agent}
        _ydl_info_masked = dict(ydl_info_opts)
        if _ydl_info_masked.get("http_headers"):
            _ydl_info_masked["http_headers"] = {
                k: ("***" if k.lower() == "authorization" else v)
                for k, v in _ydl_info_masked["http_headers"].items()
            }
        print(
            f"[ydl_opts] {_ydl_info_masked}",
            flush=True,
        )
        try:
            with yt_dlp.YoutubeDL(ydl_info_opts) as ydl:
                info = ydl.extract_info(url, download=False)
        except DownloadCancelled:
            raise
        except yt_dlp.utils.DownloadError as e:
            err_msg = _format_download_error(url, e)
            if _is_auth_required(err_msg):
                die(_t_error("error_auth_required", "pl"))
            die(f"Nie można pobrać informacji ze źródła: {err_msg}")
        except Exception as e:  # noqa: BLE001
            die(f"Nieoczekiwany błąd podczas analizy URL: {e}")

        ctx.check_cancelled()
        if not info:
            die("Nie udało się pobrać metadanych (niedostępny materiał lub nieprawidłowy URL).")

        extractor = info.get("extractor") or "nieznane"
        print(f"Źródło: {extractor} | {url}", flush=True)

        is_live = bool(info.get("is_live") or info.get("live_status") == "is_live")
        if is_live:
            print(
                "UWAGA: Wykryto transmisję na żywo (LIVE). "
                "Nagrywanie będzie trwało do momentu kliknięcia Stop / przerwania.",
                flush=True,
            )

        try:
            if is_live and record_live_stream(
                info, out_root, ffmpeg_path, media_format=media_format, source_url=url
            ):
                append_history({
                    "url": url,
                    "title": info.get("title", ""),
                    "artist": info.get("artist", ""),
                    "format": media_format,
                    "status": "live_recorded",
                    "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
                })
                return
            if info.get("_type") == "playlist" or info.get("entries"):
                handle_playlist(url, info, out_root, ffmpeg_path, media_format=media_format, embed_thumbnail=embed_thumbnail, normalize=normalize, metadata=metadata, proxy=proxy, user_agent=user_agent, max_workers=max_workers, job_context=ctx, cookies_from_browser=cookies_from_browser, cookiefile=cookiefile)
            else:
                handle_single_video(url, info, out_root, ffmpeg_path, media_format=media_format, embed_thumbnail=embed_thumbnail, normalize=normalize, metadata=metadata, proxy=proxy, user_agent=user_agent, job_context=ctx, cookies_from_browser=cookies_from_browser, cookiefile=cookiefile)
            append_history({
                "url": url,
                "title": info.get("title", ""),
                "artist": info.get("artist", ""),
                "format": media_format,
                "status": "downloaded",
                "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
            })
        except yt_dlp.utils.DownloadError as e:
            append_history({
                "url": url,
                "title": info.get("title", ""),
                "artist": info.get("artist", ""),
                "format": media_format,
                "status": "error",
                "error": str(e),
                "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
            })
            err_msg = _format_download_error(url, e)
            if _is_auth_required(err_msg):
                die(_t_error("error_auth_required", "pl"))
            die(f"Błąd pobierania: {err_msg}")
    finally:
        ctx.cancel_event = None


# ── CLI ──
def die(msg, code=1):
    print(f"BŁĄD: {msg}")
    sys.exit(code)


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
        default=True,
        help="Embed YouTube thumbnail as ID3 cover in MP3 (enabled by default)",
    )
    parser.add_argument(
        "--no-thumbnail",
        action="store_false",
        dest="embed_thumbnail",
        help="Disable thumbnail embedding",
    )
    parser.add_argument(
        "--normalize",
        action="store_true",
        default=False,
        help="Normalize loudness to -16 LUFS (ffmpeg loudnorm)",
    )
    parser.add_argument(
        "--artist",
        default=None,
        help="Artist (ID3 / MP4 metadata)",
    )
    parser.add_argument(
        "--album",
        default=None,
        help="Album (ID3 / MP4 metadata)",
    )
    parser.add_argument(
        "--genre",
        default=None,
        help="Genre (ID3 / MP4 metadata)",
    )
    parser.add_argument(
        "--year",
        default=None,
        help="Release year (ID3 / MP4 metadata)",
    )
    parser.add_argument(
        "--comment",
        default=None,
        help="Comment (ID3 / MP4 metadata)",
    )
    parser.add_argument(
        "--proxy",
        default=None,
        help="Proxy server for yt-dlp (e.g. http://127.0.0.1:8080)",
    )
    parser.add_argument(
        "--user-agent",
        default=None,
        help="Custom User-Agent (default: built-in rotation)",
    )
    parser.add_argument(
        "--cookies-from-browser",
        default=None,
        help="Load cookies from browser (chrome, firefox, edge, safari, opera, brave, ...)",
    )
    parser.add_argument(
        "--cookies",
        default=None,
        help="Path to cookies.txt file (exported from browser, e.g. via Get cookies.txt LOCALLY extension)",
    )
    playlist_group = parser.add_mutually_exclusive_group()
    playlist_group.add_argument(
        "--no-playlist",
        action="store_true",
        help="Download only a single video even if the URL contains a list= parameter.",
    )
    playlist_group.add_argument(
        "--playlist",
        action="store_true",
        help="Force download of the whole playlist (also for automatic Mix RD... lists).",
    )
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--urls-file",
        default=None,
        help="Text file with a list of URLs (one per line) to process in batches.",
    )
    mode_group.add_argument(
        "--retag",
        default=None,
        help="Path to an existing MP3/MP4 file to retag with metadata (without downloading)",
    )
    mode_group.add_argument(
        "--skip-existing",
        action="store_true",
        default=False,
        help="Skip download if the file already exists in the destination folder",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        default=False,
        help="Overwrite existing files (used with --skip-existing)",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=4,
        help="Liczba równoległych wątków dla pobierania playlisty (domyślnie 4)",
    )
    args = parser.parse_args()

    playlist_mode = "single" if args.no_playlist else ("playlist" if args.playlist else "auto")
    metadata = {
        "artist": args.artist,
        "album": args.album,
        "genre": args.genre,
        "date": args.year,
        "comment": args.comment,
    }
    user_agent = args.user_agent or rotate_user_agent()

    try:
        if args.urls_file:
            urls_file = Path(args.urls_file)
            if not urls_file.exists():
                die(f"Nie znaleziono pliku: {urls_file}")
            urls = []
            for line in urls_file.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line and not line.startswith("#"):
                    urls.append(line)
            if not urls:
                die("Plik URLi jest pusty.")
            print(f"Znaleziono {len(urls)} URLi do przetworzenia", flush=True)
            for i, u in enumerate(urls, 1):
                print(f"[{i}/{len(urls)}] {u}", flush=True)
                try:
                    run_download(
                        u,
                        out_dir=args.out,
                        playlist_mode=playlist_mode,
                        media_format=args.format,
                        embed_thumbnail=args.embed_thumbnail,
                        normalize=args.normalize,
                        metadata=metadata,
                        proxy=args.proxy,
                        user_agent=user_agent,
                        skip_existing=args.skip_existing,
                        force=args.force,
                        max_workers=args.workers,
                        cookies_from_browser=args.cookies_from_browser,
                        cookiefile=args.cookies,
                    )
                except SystemExit as e:
                    if e.code != 0:
                        print(f"Pominięto (błąd): {u}", flush=True)
                except DownloadCancelled:
                    print("Anulowano przez użytkownika.", flush=True)
                    break
            print(f"Zakończono przetwarzanie {len(urls)} URLi", flush=True)
        elif args.retag:
            retag_path = Path(args.retag)
            if not retag_path.exists():
                die(f"Nie znaleziono pliku: {retag_path}")
            run_download(
                str(retag_path),
                out_dir=args.out,
                playlist_mode=playlist_mode,
                media_format=args.format,
                embed_thumbnail=args.embed_thumbnail,
                normalize=args.normalize,
                metadata=metadata,
                proxy=args.proxy,
                user_agent=user_agent,
                retag=True,
                max_workers=args.workers,
                cookies_from_browser=args.cookies_from_browser,
                cookiefile=args.cookies,
            )
        else:
            url = args.url or input("Wklej URL dowolnego serwisu yt-dlp: ").strip()
            run_download(
                url,
                out_dir=args.out,
                playlist_mode=playlist_mode,
                media_format=args.format,
                embed_thumbnail=args.embed_thumbnail,
                normalize=args.normalize,
                metadata=metadata,
                proxy=args.proxy,
                user_agent=user_agent,
                skip_existing=args.skip_existing,
                force=args.force,
                max_workers=args.workers,
                cookies_from_browser=args.cookies_from_browser,
                cookiefile=args.cookies,
            )
    except DownloadCancelled:
        die("Anulowano przez użytkownika.", code=130)


if __name__ == "__main__":
    main()
