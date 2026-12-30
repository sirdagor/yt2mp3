#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
yt2mp3.py
Pobiera audio z YouTube i zapisuje jako MP3 (VBR, q=0) za pomocą yt-dlp + ffmpeg.

Wymagania:
    pip install yt-dlp
    ffmpeg dostępny w PATH (https://ffmpeg.org/download.html)

Uruchomienie:
    python yt2mp3.py "https://youtube.com/watch?v=..."
    python yt2mp3.py --out D:\\Muzyka "https://youtube.com/playlist?list=..."
"""

import argparse
import glob
import html as html_lib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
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
        pct = (downloaded / total * 100) if total else 0.0
        speed = d.get("speed") or 0
        eta = d.get("eta") or 0
        filename = d.get("filename") or ""
        filename = Path(filename).name

        key = filename
        last = _last_progress.get(key)
        # Drukuj tylko gdy postęp zmienił się conajmniej o 1% lub minęła sekunda.
        now = time.time()
        if last is not None and abs(pct - last[0]) < 1.0 and abs(now - last[1]) < 1.0:
            return
        _last_progress[key] = (pct, now)

        speed_mb = speed / 1024 / 1024 if speed else 0
        eta_str = f"{eta:02d}:{(eta % 60):02d}" if eta else "--:--"
        total_mb = total / 1024 / 1024 if total else 0
        print(
            f"[download] {pct:5.1f}% of {total_mb:.2f}MiB at {speed_mb:.2f}MiB/s ETA {eta_str}  {filename}"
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


def cut_with_ffmpeg(full_path, segments, out_dir, ffmpeg_path=None):
    total = len(segments)
    ffmpeg_bin = ffmpeg_path or "ffmpeg"
    for i, (start, title) in enumerate(segments):
        _check_cancelled()
        out_name = f"{i + 1:02d} - {safe_name(title)}.mp3"
        print(f"[item] {i + 1}/{total}  {out_name}", flush=True)
        out_path = out_dir / out_name
        cmd = [ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error"]
        cmd += ["-ss", str(start)]
        if i + 1 < total:
            cmd += ["-to", str(segments[i + 1][0])]
        cmd += [
            "-i", str(full_path),
            "-map", "0:a:0",
            "-c:a", "libmp3lame", "-q:a", "0",
            "-id3v2_version", "3",
            "-metadata", f"title={title}",
            "-metadata", f"track={i + 1}/{total}",
            str(out_path),
        ]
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


def download_spotify_track_fallback(url, out_root, ffmpeg_path=None):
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
    opts = {
        "format": "bestaudio/best",
        "outtmpl": out_tmpl,
        "postprocessors": [{
            "key": "FFmpegExtractAudio",
            "preferredcodec": "mp3",
            "preferredquality": "0",
        }],
        "quiet": True,
        "no_warnings": False,
        "logger": _YdlLogger(),
        "noplaylist": True,
        "progress_hooks": [progress_hook],
        "postprocessor_hooks": [postprocessor_hook],
    }
    if ffmpeg_path:
        opts["ffmpeg_location"] = ffmpeg_path
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.download([f"ytsearch1:{query}"])
    except yt_dlp.utils.DownloadError as e:
        die(f"Nie udało się pobrać utworu '{query}' z YouTube: {e}")
    print(f"Gotowe: zapisano utwór ze Spotify jako MP3 w {out_root}", flush=True)


def handle_spotify(url, out_root, ffmpeg_path=None):
    """Hybrydowa obsługa linków Spotify: spotdl (jeśli dostępny) lub fallback ytsearch1."""
    spotdl_cmd = find_spotdl_command()
    if spotdl_cmd:
        download_spotify_with_spotdl(url, out_root, spotdl_cmd)
        return

    resource_type = get_spotify_resource_type(url)
    if resource_type in {"playlist", "album", "artist"}:
        die(
            f"Pobieranie zasobu Spotify typu '{resource_type}' wymaga narzędzia spotdl.\n"
            "Zainstaluj je poleceniem: pip install spotdl"
        )

    download_spotify_track_fallback(url, out_root, ffmpeg_path=ffmpeg_path)


def download_single_audio(url, out_tmpl, extra=None, ffmpeg_path=None):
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
    opts["progress_hooks"] = [progress_hook]
    with yt_dlp.YoutubeDL(opts) as ydl:
        ydl.download([url])


def handle_single_video(url, info, out_root, ffmpeg_path=None):
    title = info.get("title") or "film"
    chapters = info.get("chapters") or []
    description = info.get("description") or ""

    if chapters:
        movie_dir = out_root / safe_name(title)
        movie_dir.mkdir(parents=True, exist_ok=True)
        opts = {
            "format": "bestaudio/best",
            "outtmpl": str(movie_dir / "%(title)s.%(ext)s"),
            "postprocessors": [{
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": "0",
            }],
            "split_chapters": True,
            "quiet": True,
            "no_warnings": False,
            "logger": _YdlLogger(),
            "noplaylist": True,
            "progress_hooks": [progress_hook],
        }
        if ffmpeg_path:
            opts["ffmpeg_location"] = ffmpeg_path
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.download([url])
        print(f"Gotowe: rozdziały zapisano do {movie_dir}")
        return

    segments = parse_description_timestamps(description)
    if len(segments) >= 2:
        movie_dir = out_root / safe_name(title)
        movie_dir.mkdir(parents=True, exist_ok=True)
        tmp_root = out_root / TEMP_SUBDIR
        tmp_root.mkdir(parents=True, exist_ok=True)

        video_id = info.get("id") or "audio"
        tmpl = str(tmp_root / f"full_{video_id}.%(ext)s")
        download_single_audio(url, tmpl, ffmpeg_path=ffmpeg_path)

        candidates = list(tmp_root.glob(f"full_{video_id}.*"))
        if not candidates:
            die(f"Nie znaleziono pobranego pliku tymczasowego w {tmp_root}")
        full_path = candidates[0]

        try:
            cut_with_ffmpeg(full_path, segments, movie_dir, ffmpeg_path=ffmpeg_path)
        finally:
            try:
                full_path.unlink(missing_ok=True)
            except OSError:
                pass
        print(f"Gotowe: utwory z opisów zapisano do {movie_dir}")
    else:
        opts = {
            "format": "bestaudio/best",
            "outtmpl": str(out_root / "%(title)s.%(ext)s"),
            "postprocessors": [{
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": "0",
            }],
            "quiet": True,
            "no_warnings": False,
            "logger": _YdlLogger(),
            "noplaylist": True,
            "progress_hooks": [progress_hook],
        }
        if ffmpeg_path:
            opts["ffmpeg_location"] = ffmpeg_path
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.download([url])
        print(f"Gotowe: pojedynczy plik MP3 zapisano w {out_root}")


def handle_playlist(url, info, out_root, ffmpeg_path=None):
    global _current_playlist_total, _last_item_reported
    playlist_title = info.get("title") or "playlist"
    entries = list(info.get("entries") or [])
    count = info.get("playlist_count") or len(entries)
    _current_playlist_total = count or None
    _last_item_reported = None
    print(f"Wykryto playlistę: {playlist_title} ({count} pozycji)", flush=True)

    playlist_dir = out_root / safe_name(playlist_title)
    playlist_dir.mkdir(parents=True, exist_ok=True)

    opts = {
        "format": "bestaudio/best",
        "outtmpl": str(playlist_dir / "%(playlist_index)02d - %(title)s.%(ext)s"),
        "postprocessors": [{
            "key": "FFmpegExtractAudio",
            "preferredcodec": "mp3",
            "preferredquality": "0",
        }],
        "noplaylist": False,
        "ignoreerrors": True,
        "quiet": True,
        "no_warnings": False,
        "logger": _YdlLogger(),
        "progress_hooks": [progress_hook],
        "postprocessor_hooks": [postprocessor_hook],
    }
    if ffmpeg_path:
        opts["ffmpeg_location"] = ffmpeg_path
    with yt_dlp.YoutubeDL(opts) as ydl:
        ydl.download([url])
    print(f"Gotowe: playlista zapisana do {playlist_dir}")


def run_download(url, out_dir=DEFAULT_OUT, playlist_mode="auto", cancel_event=None):
    """Główna logika pobierania — używana zarówno przez CLI, jak i wbudowana w GUI."""
    global _active_cancel_event, _current_playlist_total, _last_item_reported
    _active_cancel_event = cancel_event
    _current_playlist_total = None
    _last_item_reported = None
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

        if is_spotify_url(url):
            handle_spotify(url, out_root, ffmpeg_path)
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
        try:
            with yt_dlp.YoutubeDL(ydl_info_opts) as ydl:
                info = ydl.extract_info(url, download=False)
        except DownloadCancelled:
            raise
        except yt_dlp.utils.DownloadError as e:
            die(f"Nie można pobrać informacji z YouTube: {e}")
        except Exception as e:  # noqa: BLE001
            die(f"Nieoczekiwany błąd podczas analizy URL: {e}")

        _check_cancelled()
        if not info:
            die("Nie udało się pobrać metadanych (niedostępny film lub nieprawidłowy URL).")

        if not noplaylist and (info.get("_type") == "playlist" or info.get("entries")):
            handle_playlist(url, info, out_root, ffmpeg_path)
        else:
            handle_single_video(url, info, out_root, ffmpeg_path)
    finally:
        _active_cancel_event = None
        _current_playlist_total = None
        _last_item_reported = None


def main():
    parser = argparse.ArgumentParser(
        description="Pobiera audio z YouTube jako MP3 (VBR q=0) przez yt-dlp + ffmpeg."
    )
    parser.add_argument("url", nargs="?", help="URL YouTube (film lub playlista)")
    parser.add_argument(
        "--out",
        default=str(DEFAULT_OUT),
        help="Katalog docelowy (domyślnie C:\\AI\\mp3)",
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
    args = parser.parse_args()

    url = args.url or input("Wklej URL YouTube lub Spotify: ").strip()
    playlist_mode = "single" if args.no_playlist else ("playlist" if args.playlist else "auto")
    try:
        run_download(url, out_dir=args.out, playlist_mode=playlist_mode)
    except DownloadCancelled:
        die("Anulowano przez użytkownika.", code=130)


if __name__ == "__main__":
    main()