#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
yt2mp3.py
Pobiera audio/wideo z dowolnego serwisu obsługiwanego przez yt-dlp i zapisuje jako MP3 (VBR q=0) lub MP4.
Obsługuje YouTube, Spotify, Twitch, Kick, Vimeo, Facebook, Instagram i setki innych serwisów.

Wymagania:
    pip install yt-dlp
    ffmpeg dostępny w PATH (https://ffmpeg.org/download.html)

Uruchomienie:
    python yt2mp3.py "https://youtube.com/watch?v=..."
    python yt2mp3.py --out D:\\Muzyka "https://youtube.com/playlist?list=..."
"""

import argparse
from collections import deque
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
from urllib.parse import parse_qs, urlparse

try:
    import yt_dlp
    from yt_dlp.utils import sanitize_filename
except ImportError:
    print("BŁĄD: brak biblioteki yt-dlp. Zainstaluj: pip install yt-dlp")
    sys.exit(1)

DEFAULT_OUT = Path("C:/AI/mp3")
TEMP_SUBDIR = ".tmp"
HISTORY_FILE = DEFAULT_OUT / "downloads.json"

USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:121.0) Gecko/20100101 Firefox/121.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.2 Safari/605.1.15",
]

_user_agent_index = 0


def rotate_user_agent():
    """Zwraca kolejny User-Agent z listy (rotacja)."""
    global _user_agent_index
    ua = USER_AGENTS[_user_agent_index % len(USER_AGENTS)]
    _user_agent_index += 1
    return ua


def append_history(record):
    """Dodaje rekord pobrania do pliku historii (downloads.json)."""
    try:
        HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
        history = []
        if HISTORY_FILE.exists():
            try:
                history = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
                if not isinstance(history, list):
                    history = []
            except (json.JSONDecodeError, OSError):
                history = []
        history.append(record)
        # Zachowaj tylko ostatnie 1000 rekordów
        history = history[-1000:]
        HISTORY_FILE.write_text(
            json.dumps(history, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except OSError:
        pass


def load_history():
    """Wczytuje historię pobrań z downloads.json."""
    try:
        if HISTORY_FILE.exists():
            data = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return data
    except (json.JSONDecodeError, OSError):
        pass
    return []


def is_duplicate(out_root, title, artist):
    """Sprawdza czy plik o danym tytule/artyście już istnieje w folderze docelowym."""
    stem = safe_name(title)
    if artist:
        stem = safe_name(f"{artist} - {title}")
    # Sprawdź MP3 i MP4
    for ext in ("mp3", "mp4"):
        if (out_root / f"{stem}.{ext}").exists():
            return True
        # Sprawdź też z numeracją (1), (2) itp.
        for i in range(1, 10):
            if (out_root / f"{stem} ({i}).{ext}").exists():
                return True
    return False

_active_cancel_event = None
_current_playlist_total = None
_last_item_reported = None


class DownloadCancelled(Exception):
    """Rzucane, gdy użytkownik anuluje bieżące pobieranie."""


def _is_cancelled():
    return _active_cancel_event is not None and _active_cancel_event.is_set()


def _check_cancelled():
    if _is_cancelled():
        raise DownloadCancelled("Anulowano przez użytkownika.")


def _no_window_kwargs():
    if sys.platform.startswith("win"):
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}

TIMESTAMP_LEADING = re.compile(
    r"^\s*(?P<time>(?:\d{1,2}:)?\d{2}:\d{2})\s*(?:[-–—:|]?\s*)(?P<title>.+?)\s*$",
    re.MULTILINE,
)
TIMESTAMP_TRAILING = re.compile(
    r"^\s*(?P<title>.+?)\s*(?:[-–—:|]?\s*)?(?P<time>(?:\d{1,2}:)?\d{2}:\d{2})\s*$",
    re.MULTILINE,
)


def die(msg, code=1):
    print(f"BŁĄD: {msg}")
    sys.exit(code)


def _ffmpeg_candidates():
    """Typowe lokalizacje ffmpeg na Windows, które mogą nie być w PATH."""
    candidates = [
        r"C:\ffmpeg\bin\ffmpeg.exe",
        r"C:\Program Files\ffmpeg\bin\ffmpeg.exe",
        r"C:\Program Files (x86)\ffmpeg\bin\ffmpeg.exe",
    ]
    # Narzędzia dostarczane przez Hermes (WindowsApps) — wersja może się zmieniać.
    hermes_base = Path("C:/Program Files/WindowsApps")
    if hermes_base.exists():
        for match in hermes_base.glob(
            "NousResearchInc.HermesAgent_*/app/resources/agent-payload/tools/ffmpeg-*/bin/ffmpeg.exe"
        ):
            candidates.append(str(match))

    # Domyślna lokalizacja winget (wersjonowane podfoldery).
    winget_base = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Packages"
    if winget_base.exists():
        # Szukaj ffmpeg.exe w dowolnym podfolderze pakietów winget.
        for match in winget_base.rglob("ffmpeg.exe"):
            candidates.append(str(match))
    return candidates


def find_ffmpeg():
    """Zwraca ścieżkę do ffmpeg.exe lub None, jeśli nie znaleziono."""
    # 1) Już w PATH
    which = shutil.which("ffmpeg")
    if which:
        return which

    # 2) Typowe lokalizacje na dysku
    for cand in _ffmpeg_candidates():
        if Path(cand).exists():
            return cand

    # 3) Fallback: natywne `where ffmpeg.exe`
    try:
        result = subprocess.run(
            ["where", "ffmpeg.exe"],
            capture_output=True,
            text=True,
            check=False,
            **_no_window_kwargs(),
        )
        if result.returncode == 0 and result.stdout.strip():
            return result.stdout.strip().splitlines()[0]
    except (OSError, subprocess.SubprocessError):
        pass

    return None


def ensure_ffmpeg():
    """Sprawdza dostępność ffmpeg i zwraca ścieżkę do wykonywalnika."""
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


def time_to_seconds(t):
    parts = [int(p) for p in t.split(":")]
    if len(parts) == 3:
        return parts[0] * 3600 + parts[1] * 60 + parts[2]
    return parts[0] * 60 + parts[1]


def safe_name(name, max_len=150):
    name = sanitize_filename(name or "unknown", restricted=True) or "unknown"
    name = name.strip().strip(" .")
    return name[:max_len] or "unknown"


def build_metadata_args(metadata):
    """Zwraca listę argumentów ffmpeg -metadata na podstawie dict metadanych."""
    if not metadata:
        return []
    args = []
    mapping = {
        "title": "title",
        "artist": "artist",
        "album": "album",
        "genre": "genre",
        "date": "date",
        "year": "date",
        "composer": "composer",
        "comment": "comment",
        "track": "track",
    }
    for key, ffmpeg_key in mapping.items():
        val = metadata.get(key)
        if val is not None and str(val).strip():
            args += ["-metadata", f"{ffmpeg_key}={val}"]
    return args


def extract_metadata_from_info(info):
    """Wyciąga dostępne metadane z info_dict yt-dlp i parsuje opis YouTube."""
    metadata = {}
    title = info.get("title") or ""
    description = info.get("description") or ""
    uploader = info.get("uploader") or ""
    upload_date = info.get("upload_date") or ""
    webpage_url = info.get("webpage_url") or ""

    # --- Podstawowe pola z info_dict ---
    for key in ("title", "artist", "album", "genre", "composer"):
        val = info.get(key)
        if val:
            metadata[key] = val

    # release_year / release_date
    for key in ("release_year", "release_date"):
        val = info.get(key)
        if val:
            metadata["date"] = str(val)
            break

    # track number
    for key in ("track", "track_number", "playlist_index"):
        val = info.get(key)
        if val:
            metadata["track"] = str(val)
            break

    # --- Automatyczne parsowanie opisu YouTube ---
    desc_meta = _parse_description_metadata(description)
    for key, val in desc_meta.items():
        if key not in metadata or not metadata[key]:
            metadata[key] = val

    # --- Artysta: fallback z tytułu "Artysta - Tytuł" lub z uploader ---
    if not metadata.get("artist"):
        if uploader and uploader.lower() not in ("youtube", "youtube music", "topic"):
            metadata["artist"] = uploader
        elif " - " in title:
            candidate = title.split(" - ", 1)[0].strip()
            if len(candidate) < 100:
                metadata["artist"] = candidate

    # --- Rok: fallback z upload_date (YYYYMMDD -> YYYY) ---
    if not metadata.get("date") and upload_date:
        try:
            metadata["date"] = str(int(upload_date[:4]))
        except (ValueError, IndexError):
            pass

    # --- Komentarz: opis lub URL źródła ---
    if not metadata.get("comment"):
        if description:
            metadata["comment"] = description[:500].strip()
        elif webpage_url:
            metadata["comment"] = f"Source: {webpage_url}"

    return metadata


def _parse_description_metadata(description):
    """Parsuje opis YouTube w poszukiwaniu artysty, albumu, gatunku, roku."""
    metadata = {}
    if not description:
        return metadata

    lines = [line.strip() for line in description.splitlines() if line.strip()]

    # Wzorce klucz-wartość: "Artist: ...", "Album: ...", "Genre: ...", "Year: ...", "Released: ..."
    kv_patterns = {
        "artist": r"(?:artist|wykonawca|artysta)\s*[:=]\s*(.+)",
        "album": r"(?:album|płyta)\s*[:=]\s*(.+)",
        "genre": r"(?:genre|gatunek|styl)\s*[:=]\s*(.+)",
        "date": r"(?:year|rok|released|wydany|premiera)\s*[:=]\s*(\d{4})",
        "comment": r"(?:comment|opis)\s*[:=]\s*(.+)",
    }
    for key, pattern in kv_patterns.items():
        for line in lines:
            m = re.search(pattern, line, re.IGNORECASE)
            if m:
                val = m.group(1).strip().strip('"').strip("'")
                if val:
                    metadata[key] = val
                    break

    # Rok z copyright: "℗ 2024 Label" lub "© 2024"
    if "date" not in metadata:
        for line in lines:
            m = re.search(r"[℗©]\s*(\d{4})", line)
            if m:
                metadata["date"] = m.group(1)
                break

    # Artysta z linii typu "Artysta - Tytuł" jeśli opis zaczyna się od takiej linii
    if "artist" not in metadata and lines:
        first_line = lines[0]
        if " - " in first_line and len(first_line) < 150:
            candidate = first_line.split(" - ", 1)[0].strip()
            if len(candidate) < 100:
                metadata["artist"] = candidate

    return metadata


def merge_metadata(info_metadata, user_metadata):
    """Łączy metadane z yt-dlp z tymi podanymi przez użytkownika (użytkownik ma priorytet)."""
    merged = dict(info_metadata)
    for key, val in (user_metadata or {}).items():
        if val is not None and str(val).strip():
            merged[key] = val
    return merged


_last_progress = {}


def progress_hook(d):
    """Wyświetla postęp pobierania yt-dlp w konsoli / logach GUI."""
    global _last_item_reported
    _check_cancelled()

    info = d.get("info_dict") or {}
    idx = info.get("playlist_index")
    total = info.get("n_entries") or _current_playlist_total
    if idx and total:
        item_key = (int(idx), int(total))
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
        last = _last_progress.get(key)
        now = time.time()

        if is_live:
            downloaded_mb = downloaded / 1024 / 1024
            if last is not None and abs(downloaded_mb - last[0]) < 1.0 and abs(now - last[1]) < 1.0:
                return
            _last_progress[key] = (downloaded_mb, now)
            print(f"[download] LIVE  {downloaded_mb:.2f}MiB at {speed_mb:.2f}MiB/s  {filename}", flush=True)
            return

        pct = (downloaded / total * 100) if total else 0.0
        # Drukuj tylko gdy postęp zmienił się co najmniej o 1% lub minęła sekunda.
        if last is not None and abs(pct - last[0]) < 1.0 and abs(now - last[1]) < 1.0:
            return
        _last_progress[key] = (pct, now)

        eta_str = f"{eta:02d}:{(eta % 60):02d}" if eta else "--:--"
        total_mb = total / 1024 / 1024 if total else 0
        print(
            f"[download] {pct:5.1f}% of {total_mb:.2f}MiB at {speed_mb:.2f}MiB/s ETA {eta_str}  {filename}",
            flush=True,
        )
    elif status == "finished":
        filename = Path(d.get("filename") or "").name
        print(f"[download] Zakończono pobieranie: {filename}")
        _last_progress.pop(filename, None)


def postprocessor_hook(d):
    """Sprawdza anulowanie również podczas konwersji postprocessora (np. ffmpeg)."""
    _check_cancelled()


def parse_description_timestamps(description):
    entries = {}
    for pattern in (TIMESTAMP_LEADING, TIMESTAMP_TRAILING):
        for m in pattern.finditer(description or ""):
            t = m.group("time")
            title = m.group("title").strip()
            if not title or len(title) < 2:
                continue
            try:
                sec = time_to_seconds(t)
            except ValueError:
                continue
            entries.setdefault(sec, title)
    return sorted(entries.items())


def download_thumbnail(info, out_dir, ffmpeg_path=None):
    """Pobiera miniaturę (okładkę) z YouTube i zwraca ścieżkę do pliku lub None."""
    thumb_url = info.get("thumbnail")
    if not thumb_url:
        return None
    video_id = info.get("id") or "cover"
    out_path = out_dir / f"cover_{video_id}.jpg"
    try:
        req = urllib.request.Request(thumb_url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = resp.read()
        out_path.write_bytes(data)
        return out_path
    except (urllib.error.URLError, OSError):
        return None


def embed_cover_audio(audio_path, cover_path, ffmpeg_path=None, normalize=False, metadata=None):
    """Dodaje okładkę jako załącznik ID3 i opcjonalnie normalizuje głośność przez ffmpeg."""
    tmp_path = audio_path.with_suffix(".tmp_cover.mp3")
    ffmpeg_bin = ffmpeg_path or "ffmpeg"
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
    subprocess.run(cmd, check=True, **_no_window_kwargs())
    if tmp_path.exists():
        tmp_path.replace(audio_path)


def embed_metadata_only(path, metadata, ffmpeg_path=None):
    """Dodaje/aktualizuje metadane ID3 w istniejącym pliku MP3/MP4 bez przekodowania audio."""
    tmp_path = path.with_suffix(path.suffix + ".tmp_meta")
    ffmpeg_bin = ffmpeg_path or "ffmpeg"
    cmd = [ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error"]
    cmd += ["-i", str(path)]
    cmd += ["-c", "copy"]
    cmd += build_metadata_args(metadata or {})
    cmd += ["-id3v2_version", "3"]
    cmd += [str(tmp_path)]
    subprocess.run(cmd, check=True, **_no_window_kwargs())
    if tmp_path.exists():
        tmp_path.replace(path)


def retag_file(path, metadata, ffmpeg_path=None, cover_path=None, normalize=False):
    """Nadaje/aktualizuje metadane i opcjonalnie okładkę w istniejącym pliku MP3/MP4 bez ponownego pobierania."""
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"Plik nie istnieje: {path}")

    # 1) Metadane ID3 bez przekodowania
    embed_metadata_only(path, metadata, ffmpeg_path=ffmpeg_path)

    # 2) Opcjonalna normalizacja głośności (wymaga przekodowania audio)
    if normalize:
        tmp_path = path.with_suffix(path.suffix + ".tmp_norm")
        ffmpeg_bin = ffmpeg_path or "ffmpeg"
        cmd = [
            ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error",
            "-i", str(path),
            "-c:a", "libmp3lame", "-q:a", "0",
            "-af", "loudnorm=I=-16:LRA=11:TP=-1.5",
            "-id3v2_version", "3",
        ]
        cmd += build_metadata_args(metadata or {})
        cmd += [str(tmp_path)]
        subprocess.run(cmd, check=True, **_no_window_kwargs())
        if tmp_path.exists():
            tmp_path.replace(path)

    # 3) Opcjonalna okładka (wymaga przekodowania strumienia wideo)
    if cover_path and Path(cover_path).exists():
        tmp_path = path.with_suffix(path.suffix + ".tmp_cover")
        ffmpeg_bin = ffmpeg_path or "ffmpeg"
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
        subprocess.run(cmd, check=True, **_no_window_kwargs())
        if tmp_path.exists():
            tmp_path.replace(path)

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
        cmd += build_metadata_args(metadata or {})
        if cover_path and cover_path.exists():
            cmd += ["-c:v", "copy", "-id3v2_version", "3"]
            cmd += ['-metadata:s:v', "title=\"Album cover\""]
            cmd += ['-metadata:s:v', "comment=\"Cover (front)\""]
        cmd += ["-id3v2_version", "3"]
        cmd += [str(out_path)]
        subprocess.run(cmd, check=True, **_no_window_kwargs())


class _YdlLogger:
    """Przekazuje ostrzeżenia i błędy yt-dlp na wyjście, wyciszając szum debug."""

    def debug(self, msg):
        pass

    def warning(self, msg):
        print(f"UWAGA: {msg}", flush=True)

    def error(self, msg):
        print(f"BŁĄD yt-dlp: {msg}", flush=True)


def is_youtube_mix_with_video(url):
    """Zwraca True, jeśli URL wskazuje na konkretny film w automatycznym Mixie (list=RD...)."""
    try:
        query = parse_qs(urlparse(url).query)
    except ValueError:
        return False
    video_ids = query.get("v", [])
    list_ids = query.get("list", [])
    return bool(video_ids and any(lid.startswith("RD") for lid in list_ids))


def is_spotify_url(url):
    """Zwraca True, jeśli URL należy do Spotify (link HTTP lub URI spotify:)."""
    raw = (url or "").strip()
    if raw.lower().startswith("spotify:"):
        return True
    try:
        host = urlparse(raw).netloc.lower()
    except ValueError:
        return False
    return host in {"open.spotify.com", "play.spotify.com", "spotify.link"}


def is_twitch_url(url):
    """Zwraca True, jeśli URL należy do Twitcha (VOD, klip, transmisja live lub kolekcja)."""
    try:
        host = urlparse((url or "").strip()).netloc.lower()
    except ValueError:
        return False
    return host in {"twitch.tv", "www.twitch.tv", "m.twitch.tv", "clips.twitch.tv"}


def _format_download_error(url, err):
    """Zwraca czytelny komunikat błędu dla yt_dlp.utils.DownloadError."""
    msg = str(err)
    low = msg.lower()
    if is_twitch_url(url) and any(
        token in low for token in ("subscriber-only", "sub-only", "only available to subscribers")
    ):
        return (
            "Ten materiał na Twitchu jest dostępny tylko dla subskrybentów (sub-only) "
            "i nie można go pobrać bez autoryzacji."
        )
    return msg


def get_spotify_resource_type(url):
    """Rozpoznaje typ zasobu Spotify ('track', 'playlist', 'album', 'artist', 'unknown')."""
    raw = (url or "").strip()
    if raw.lower().startswith("spotify:"):
        parts = raw.split(":")
        return parts[1].lower() if len(parts) >= 2 else "unknown"
    try:
        parts = [p for p in urlparse(raw).path.split("/") if p]
    except ValueError:
        return "unknown"
    # Pomija ewentualny prefiks językowy np. /intl-pl/track/...
    for part in parts:
        low = part.lower()
        if low in {"track", "playlist", "album", "artist", "episode", "show"}:
            return low
    return "unknown"


def find_spotdl_command():
    """Zwraca komendę uruchomienia spotdl, jeśli jest dostępny, lub None."""
    if shutil.which("spotdl") is not None:
        return ["spotdl"]
    if importlib.util.find_spec("spotdl") is not None:
        return [sys.executable, "-m", "spotdl"]
    return None


def parse_spotify_track_html(page_html):
    """Wyciąga (artist, title) z kodu HTML strony utworu Spotify."""
    title = ""
    artist = ""

    og_title_match = re.search(
        r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\'](.*?)["\']',
        page_html,
        re.IGNORECASE,
    )
    if og_title_match:
        title = html_lib.unescape(og_title_match.group(1)).strip()

    og_desc_match = re.search(
        r'<meta[^>]+property=["\']og:description["\'][^>]+content=["\'](.*?)["\']',
        page_html,
        re.IGNORECASE,
    )
    if og_desc_match:
        desc = html_lib.unescape(og_desc_match.group(1)).strip()
        if "·" in desc:
            artist = desc.split("·", 1)[0].strip()

    if not title or not artist:
        html_title_match = re.search(r"<title>(.*?)</title>", page_html, re.IGNORECASE | re.DOTALL)
        if html_title_match:
            raw_title = html_lib.unescape(html_title_match.group(1)).strip()
            raw_title = re.sub(r"\s*\|\s*Spotify\s*$", "", raw_title, flags=re.IGNORECASE)
            by_match = re.match(r"^(?P<title>.+?)\s+-\s+.*?\bby\s+(?P<artist>.+)$", raw_title, re.IGNORECASE)
            if by_match:
                title = title or by_match.group("title").strip()
                artist = artist or by_match.group("artist").strip()
            elif not title:
                title = raw_title

    return artist, title


def fetch_spotify_track_metadata(url):
    """Pobiera (artist, title, resolved_url) dla pojedynczego utworu Spotify."""
    headers = {"User-Agent": "Mozilla/5.0"}
    req = urllib.request.Request(url, headers=headers)
    resolved_url = url
    artist = ""
    title = ""

    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            resolved_url = resp.geturl() or url
            page_html = resp.read().decode("utf-8", errors="replace")
        artist, title = parse_spotify_track_html(page_html)
    except (urllib.error.URLError, OSError):
        pass

    if not title:
        oembed_url = "https://open.spotify.com/oembed?url=" + urllib.parse.quote(resolved_url, safe="")
        try:
            oembed_req = urllib.request.Request(oembed_url, headers=headers)
            with urllib.request.urlopen(oembed_req, timeout=15) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            title = (data.get("title") or "").strip()
        except (urllib.error.URLError, OSError, json.JSONDecodeError):
            pass

    return artist, title, resolved_url


def download_spotify_with_spotdl(url, out_root, spotdl_cmd):
    """Pobiera zasób Spotify za pomocą zewnętrznego narzędzia spotdl."""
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


def _build_ydl_opts(outtmpl, media_format="mp3", ffmpeg_path=None, embed_thumbnail=False, metadata=None, proxy=None, user_agent=None, **extra):
    """Buduje opcje yt_dlp.YoutubeDL dla wybranego formatu ('mp3' lub 'mp4')."""
    opts = {
        "outtmpl": outtmpl,
        "quiet": True,
        "no_warnings": False,
        "logger": _YdlLogger(),
        "progress_hooks": [progress_hook],
        "postprocessor_hooks": [postprocessor_hook],
    }
    if proxy:
        opts["proxy"] = proxy
    if user_agent:
        opts["http_headers"] = {"User-Agent": user_agent}
    if media_format == "mp4":
        opts["format"] = "bestvideo+bestaudio/best"
        opts["merge_output_format"] = "mp4"
    else:
        opts["format"] = "bestaudio/best"
        postprocessors = [{
            "key": "FFmpegExtractAudio",
            "preferredcodec": "mp3",
            "preferredquality": "0",
        }]
        if embed_thumbnail:
            opts["writethumbnail"] = True
            postprocessors.append({"key": "EmbedThumbnail"})
        opts["postprocessors"] = postprocessors
    if ffmpeg_path:
        opts["ffmpeg_location"] = ffmpeg_path
    opts.update(extra)
    return opts


def download_spotify_track_fallback(url, out_root, ffmpeg_path=None, media_format="mp3", metadata=None, proxy=None, user_agent=None):
    """Pobiera pojedynczy utwór Spotify przez wyszukanie na YouTube (bez spotdl)."""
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
    )
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.download([f"ytsearch1:{query}"])
    except yt_dlp.utils.DownloadError as e:
        die(f"Nie udało się pobrać utworu '{query}' z YouTube: {e}")
    label = "MP4" if media_format == "mp4" else "MP3"
    print(f"Gotowe: zapisano utwór ze Spotify jako {label} w {out_root}", flush=True)


def handle_spotify(url, out_root, ffmpeg_path=None, media_format="mp3", metadata=None, proxy=None, user_agent=None):
    """Hybrydowa obsługa linków Spotify: spotdl (jeśli dostępny) lub fallback ytsearch1."""
    spotdl_cmd = find_spotdl_command()
    if spotdl_cmd and media_format != "mp4":
        download_spotify_with_spotdl(url, out_root, spotdl_cmd)
        return
    if spotdl_cmd and media_format == "mp4":
        print("UWAGA: spotdl obsługuje tylko audio; dla MP4 używam wyszukiwania wideo na YouTube.", flush=True)

    resource_type = get_spotify_resource_type(url)
    if resource_type in {"playlist", "album", "artist"}:
        die(
            f"Pobieranie zasobu Spotify typu '{resource_type}' wymaga narzędzia spotdl (tylko tryb MP3).\n"
            "Zainstaluj je poleceniem: pip install spotdl"
        )

    download_spotify_track_fallback(
        url, out_root, ffmpeg_path=ffmpeg_path, media_format=media_format,
        metadata=metadata, proxy=proxy, user_agent=user_agent,
    )


def download_single_audio(url, out_tmpl, extra=None, ffmpeg_path=None, embed_thumbnail=False, metadata=None, proxy=None, user_agent=None):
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
    if embed_thumbnail:
        opts["writethumbnail"] = True
        opts.setdefault("postprocessors", []).append({"key": "EmbedThumbnail"})
    opts["progress_hooks"] = [progress_hook]
    with yt_dlp.YoutubeDL(opts) as ydl:
        ydl.download([url])


def _unique_output_path(out_root, stem, ext):
    """Zwraca unikalną ścieżkę pliku w out_root, nie nadpisując istniejących nagrań."""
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
    """Parsuje playlistę HLS (.m3u8) i zwraca (init_url, [(seg_url, is_ad), ...])."""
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
    """Nagrywa transmisję Twitch LIVE, pomijając segmenty reklamowe twitch-stitched-ad."""
    cmd = [ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error", "-i", "pipe:0"]
    if media_format == "mp4":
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
    """Nagrywa transmisję LIVE bezpośrednio przez ffmpeg; Stop wysyła 'q' aby czysto zamknąć plik."""
    stream_url = info.get("url")
    if not stream_url:
        formats = [f for f in (info.get("formats") or []) if f.get("url")]
        if formats:
            stream_url = formats[-1]["url"]
    if not stream_url:
        return False

    ext = "mp4" if media_format == "mp4" else "mp3"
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
    if media_format == "mp4":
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


def handle_single_video(url, info, out_root, ffmpeg_path=None, media_format="mp3", embed_thumbnail=False, normalize=False, metadata=None, proxy=None, user_agent=None):
    title = info.get("title") or "film"
    chapters = info.get("chapters") or []
    description = info.get("description") or ""

    info_metadata = extract_metadata_from_info(info)
    metadata = merge_metadata(info_metadata, metadata)

    cover_path = None
    if embed_thumbnail and media_format == "mp3":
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
        )
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.download([url])
        _apply_metadata_to_folder(movie_dir, metadata, ffmpeg_path)
        print(f"Gotowe: rozdziały zapisano do {movie_dir}")
        return

    segments = parse_description_timestamps(description) if media_format == "mp3" else []
    if len(segments) >= 2:
        movie_dir = out_root / safe_name(title)
        movie_dir.mkdir(parents=True, exist_ok=True)
        tmp_root = out_root / TEMP_SUBDIR
        tmp_root.mkdir(parents=True, exist_ok=True)

        video_id = info.get("id") or "audio"
        tmpl = str(tmp_root / f"full_{video_id}.%(ext)s")
        download_single_audio(url, tmpl, ffmpeg_path=ffmpeg_path, metadata=metadata, proxy=proxy, user_agent=user_agent)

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
        )
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.download([url])
        label = "MP4" if media_format == "mp4" else "MP3"
        print(f"Gotowe: pojedynczy plik {label} zapisano w {out_root}")

        if media_format == "mp3":
            mp3_files = sorted(out_root.glob("*.mp3"), key=lambda p: p.stat().st_mtime, reverse=True)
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
    """Stosuje metadane do wszystkich plików MP3 w folderze (bez przekodowania)."""
    if not metadata:
        return
    mp3_files = sorted(folder.glob("*.mp3"), key=lambda p: p.stat().st_mtime, reverse=True)
    for mp3_file in mp3_files:
        try:
            embed_metadata_only(mp3_file, metadata, ffmpeg_path=ffmpeg_path)
            print(f"[meta] Osadzono metadane w {mp3_file.name}", flush=True)
        except subprocess.CalledProcessError as e:
            print(f"UWAGA: Nie udało się osadzić metadanych w {mp3_file.name}: {e}", flush=True)


def handle_playlist(url, info, out_root, ffmpeg_path=None, media_format="mp3", embed_thumbnail=False, normalize=False, metadata=None, proxy=None, user_agent=None):
    global _current_playlist_total, _last_item_reported
    playlist_title = info.get("title") or "playlist"
    entries = list(info.get("entries") or [])
    count = info.get("playlist_count") or len(entries)
    _current_playlist_total = count or None
    _last_item_reported = None
    print(f"Wykryto playlistę: {playlist_title} ({count} pozycji)", flush=True)

    playlist_dir = out_root / safe_name(playlist_title)
    playlist_dir.mkdir(parents=True, exist_ok=True)

    info_metadata = extract_metadata_from_info(info)
    metadata = merge_metadata(info_metadata, metadata)

    cover_path = None
    if embed_thumbnail and media_format == "mp3":
        cover_path = download_thumbnail(info, playlist_dir, ffmpeg_path=ffmpeg_path)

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
    )
    with yt_dlp.YoutubeDL(opts) as ydl:
        ydl.download([url])
    _apply_metadata_to_folder(playlist_dir, metadata, ffmpeg_path)
    print(f"Gotowe: playlista zapisana do {playlist_dir}")


def run_download(url, out_dir=DEFAULT_OUT, playlist_mode="auto", media_format="mp3", cancel_event=None, embed_thumbnail=False, normalize=False, metadata=None, proxy=None, user_agent=None, skip_existing=False, force=False, retag=False):
    """Główna logika pobierania — używana zarówno przez CLI, jak i wbudowana w GUI."""
    global _active_cancel_event, _current_playlist_total, _last_item_reported
    _active_cancel_event = cancel_event
    _current_playlist_total = None
    _last_item_reported = None
    media_format = "mp4" if str(media_format).lower() == "mp4" else "mp3"
    try:
        _check_cancelled()
        ffmpeg_path = ensure_ffmpeg()

        url = (url or "").strip()
        if not url:
            die("Nie podano URL.")

        out_root = Path(out_dir)
        try:
            out_root.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            die(f"Nie można utworzyć katalogu {out_root}: {e}")

        # --- Tryb re-tagowania istniejącego pliku ---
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

        # --- Sprawdzenie duplikatu ---
        if skip_existing and not force:
            info_quick = {}
            try:
                ydl_info_opts = {
                    "quiet": True,
                    "no_warnings": False,
                    "logger": _YdlLogger(),
                    "extract_flat": "in_playlist",
                    "noplaylist": True,
                }
                if proxy:
                    ydl_info_opts["proxy"] = proxy
                if user_agent:
                    ydl_info_opts["http_headers"] = {"User-Agent": user_agent}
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
            handle_spotify(url, out_root, ffmpeg_path, media_format=media_format, metadata=metadata, proxy=proxy, user_agent=user_agent)
            return

        noplaylist = playlist_mode == "single"
        if playlist_mode == "auto" and is_youtube_mix_with_video(url):
            noplaylist = True
            print(
                "UWAGA: Wykryto automatyczny Mix YouTube (list=RD...). "
                "Pobieram tylko wskazany utwór (użyj --playlist, aby pobrać cały Mix).",
                flush=True,
            )

        print(f"Analizuję URL: {url}", flush=True)
        ydl_info_opts = {
            "quiet": True,
            "no_warnings": False,
            "logger": _YdlLogger(),
            "extract_flat": "in_playlist",
            "noplaylist": noplaylist,
        }
        if proxy:
            ydl_info_opts["proxy"] = proxy
        if user_agent:
            ydl_info_opts["http_headers"] = {"User-Agent": user_agent}
        try:
            with yt_dlp.YoutubeDL(ydl_info_opts) as ydl:
                info = ydl.extract_info(url, download=False)
        except DownloadCancelled:
            raise
        except yt_dlp.utils.DownloadError as e:
            die(f"Nie można pobrać informacji ze źródła: {_format_download_error(url, e)}")
        except Exception as e:  # noqa: BLE001
            die(f"Nieoczekiwany błąd podczas analizy URL: {e}")

        _check_cancelled()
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
            if not noplaylist and (info.get("_type") == "playlist" or info.get("entries")):
                handle_playlist(url, info, out_root, ffmpeg_path, media_format=media_format, embed_thumbnail=embed_thumbnail, normalize=normalize, metadata=metadata, proxy=proxy, user_agent=user_agent)
            else:
                handle_single_video(url, info, out_root, ffmpeg_path, media_format=media_format, embed_thumbnail=embed_thumbnail, normalize=normalize, metadata=metadata, proxy=proxy, user_agent=user_agent)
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
            die(f"Błąd pobierania: {_format_download_error(url, e)}")
    finally:
        _active_cancel_event = None
        _current_playlist_total = None
        _last_item_reported = None


def main():
    parser = argparse.ArgumentParser(
        description="Pobiera audio (MP3) lub wideo (MP4) ze wszystkich serwisów obsługiwanych przez yt-dlp (YouTube, Spotify, Twitch, Kick, Vimeo, Facebook, Instagram i setki innych)."
    )
    parser.add_argument("url", nargs="?", help="URL dowolnego serwisu obsługiwanego przez yt-dlp")
    parser.add_argument(
        "--out",
        default=str(DEFAULT_OUT),
        help="Katalog docelowy (domyślnie C:\\AI\\mp3)",
    )
    parser.add_argument(
        "--format",
        choices=["mp3", "mp4"],
        default="mp3",
        help="Format wyjściowy: mp3 (audio VBR q=0) lub mp4 (wideo)",
    )
    parser.add_argument(
        "--embed-thumbnail",
        action="store_true",
        default=True,
        help="Osadź miniaturę YouTube jako okładkę ID3 w MP3 (domyślnie włączone)",
    )
    parser.add_argument(
        "--no-thumbnail",
        action="store_false",
        dest="embed_thumbnail",
        help="Wyłącz osadzanie miniaturki",
    )
    parser.add_argument(
        "--normalize",
        action="store_true",
        default=False,
        help="Normalizuj głośność do -16 LUFS (ffmpeg loudnorm)",
    )
    parser.add_argument(
        "--artist",
        default=None,
        help="Artysta (metadane ID3 / MP4)",
    )
    parser.add_argument(
        "--album",
        default=None,
        help="Album (metadane ID3 / MP4)",
    )
    parser.add_argument(
        "--genre",
        default=None,
        help="Gatunek (metadane ID3 / MP4)",
    )
    parser.add_argument(
        "--year",
        default=None,
        help="Rok wydania (metadane ID3 / MP4)",
    )
    parser.add_argument(
        "--comment",
        default=None,
        help="Komentarz (metadane ID3 / MP4)",
    )
    parser.add_argument(
        "--proxy",
        default=None,
        help="Serwer proxy dla yt-dlp (np. http://127.0.0.1:8080)",
    )
    parser.add_argument(
        "--user-agent",
        default=None,
        help="Niestandardowy User-Agent (domyślnie rotacja wbudowanych)",
    )
    playlist_group = parser.add_mutually_exclusive_group()
    playlist_group.add_argument(
        "--no-playlist",
        action="store_true",
        help="Pobierz tylko pojedyncze wideo, nawet jeśli URL zawiera parametr list=.",
    )
    playlist_group.add_argument(
        "--playlist",
        action="store_true",
        help="Wymuś pobranie całej playlisty (także dla automatycznych list Mix RD...).",
    )
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--urls-file",
        default=None,
        help="Plik tekstowy z listą URLi (po jednym w linii) do przetworzenia partiami",
    )
    mode_group.add_argument(
        "--retag",
        default=None,
        help="Shcieżka do istniejącego pliku MP3/MP4 do ponownego tagowania metadanymi (bez pobierania)",
    )
    mode_group.add_argument(
        "--skip-existing",
        action="store_true",
        default=False,
        help="Pomiń pobieranie jeśli plik już istnieje w folderze docelowym",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        default=False,
        help="Nadpisz istniejące pliki (w połączeniu z --skip-existing)",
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
            )
    except DownloadCancelled:
        die("Anulowano przez użytkownika.", code=130)


if __name__ == "__main__":
    main()