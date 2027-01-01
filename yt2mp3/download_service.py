# -*- coding: utf-8 -*-
"""
Download service: orchestration of single-video, playlist, Spotify and audio-only
downloads. Extracted from yt2mp3/__init__.py during PR 3 (decomposition).

All public functions are re-exported from yt2mp3/__init__.py so that
mock.patch("yt2mp3.NazwaFunkcji") in tests keeps working.
"""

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

from yt2mp3 import yt_dlp

from yt2mp3.metadata import (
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
from yt2mp3.history import (
    is_duplicate,
    DEFAULT_OUT,
    TEMP_SUBDIR,
    rotate_user_agent,
    USER_AGENTS,
)
from yt2mp3.ffmpeg_utils import (
    find_ffmpeg,
    _ffmpeg_candidates,
    _no_window_kwargs,
    download_thumbnail,
)
from yt2mp3.spotify_utils import (
    is_spotify_url,
    get_spotify_resource_type,
    find_spotdl_command,
    parse_spotify_track_html,
    fetch_spotify_track_metadata,
    _format_download_error,
    is_twitch_url,
    is_youtube_mix_with_video,
)
from yt2mp3.yt_dlp_utils import (
    _build_ydl_opts,
    _is_audio_format,
    _is_video_format,
    _YdlLogger,
)
from yt2mp3.security import sanitize_url, redact_error_message

# Import z powrotem z __init__.py (cykliczny import OK — odwołania tylko w ciałach funkcji)
from yt2mp3 import (
    DownloadCancelled,
    JobContext,
    _check_cancelled,
    _is_cancelled,
    append_history,
    die,
    progress_hook,
    postprocessor_hook,
    _format_download_error,
    _t_error,
    _BROWSER_COOKIE3_AVAILABLE,
    _YdlLogger as _YdlLoggerReexport,
)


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


def download_single_audio(url, out_tmpl, extra=None, ffmpeg_path=None, embed_thumbnail=False, metadata=None, proxy=None, user_agent=None, cookies_from_browser=None, cookiefile=None):
    """Downloads a single audio track via yt-dlp with bestaudio/best format."""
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
    with _YDL(opts) as ydl:
        ydl.download([url])


def _make_entry_progress_hook(playlist_index, total, cancel_event=None):
    """Closure progress hook for a single playlist entry (sequential mode)."""
    def hook(d):
        if cancel_event is not None and cancel_event.is_set():
            raise DownloadCancelled("Anulowano przez użytkownika.")
        # Delegate to the shared progress_hook for consistent formatting/progress
        progress_hook(d, cancel_event=cancel_event)
    return hook


def _apply_metadata_to_folder(folder, metadata, ffmpeg_path=None):
    """Applies metadata to all MP3 files in a folder (without re-encoding)."""
    if not metadata:
        return
    from yt2mp3 import embed_metadata_only
    mp3_files = sorted(folder.glob("*.mp3"), key=lambda p: p.stat().st_mtime, reverse=True)
    for mp3_file in mp3_files:
        try:
            embed_metadata_only(mp3_file, metadata, ffmpeg_path=ffmpeg_path)
            print(f"[meta] Osadzono metadane w {mp3_file.name}", flush=True)
        except subprocess.CalledProcessError as e:
            print(f"UWAGA: Nie udało się osadzić metadanych w {mp3_file.name}: {e}", flush=True)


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
    from yt2mp3 import embed_cover_audio, embed_metadata_only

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

    with _YDL(opts) as ydl:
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
    with _YDL(opts) as ydl:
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
    """Obsługa pobierania playlisty YouTube (sekwencyjnie lub równolegle)."""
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


def handle_single_video(url, info, out_root, ffmpeg_path=None, media_format="mp3", embed_thumbnail=False, normalize=False, metadata=None, proxy=None, user_agent=None, job_context=None, cookies_from_browser=None, cookiefile=None):
    """Obsługa pojedynczego wideo/utworu: rozdziały, timestampy, pojedynczy plik MP3/MP4."""
    ctx = job_context or JobContext()
    title = info.get("title") or "film"
    chapters = info.get("chapters") or []
    description = info.get("description") or ""
    from yt2mp3.download_service import embed_cover_audio, embed_metadata_only, cut_with_ffmpeg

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
        with _YDL(opts) as ydl:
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
            cut_with_ffmpeg(full_path, segments, movie_dir, ffmpeg_path=ffmpeg_path, cover_path=cover_path, normalize=normalize, metadata=metadata)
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
        with _YDL(opts) as ydl:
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
        with _YDL(opts) as ydl:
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


def run_download(url, out_dir=None, playlist_mode="auto", media_format="mp3", cancel_event=None, job_context=None, embed_thumbnail=False, normalize=False, metadata=None, proxy=None, user_agent=None, skip_existing=False, force=False, retag=False, max_workers=1, cookies_from_browser=None, cookiefile=None):
    """Main download logic — used both by CLI and embedded in GUI."""
    # Per-task context replacing global cancel/progress state.
    ctx = job_context or JobContext(cancel_event)
    from yt2mp3 import record_live_stream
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
        # Walidacja URL PRZED jakimkolwiek dostępem do sieci lub systemu (ffmpeg, cookies).
        # Blokuje file://, ftp://, javascript:, data: i inne niebezpieczne schematy.
        url = (url or "").strip()
        if not url:
            die("Nie podano URL.")
        try:
            from urllib.parse import urlparse
            parsed = urlparse(url)
        except ValueError:
            die("Nieprawidłowy URL.")
        if parsed.scheme not in ("http", "https"):
            die(f"Nieobsługiwany schemat URL: {parsed.scheme or '<brak>'}. Dozwolone: http, https.")
        if not parsed.netloc:
            die("URL nie zawiera hosta.")
        ffmpeg_path = find_ffmpeg()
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
                "url": sanitize_url(url),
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
                    "noplaylist": True,
                }
                if proxy:
                    ydl_info_opts["proxy"] = proxy
                if user_agent:
                    ydl_info_opts["http_headers"] = {"User-Agent": user_agent}
                if cookiefile:
                    ydl_info_opts["cookiefile"] = cookiefile
                if cookies_from_browser:
                    ydl_info_opts["cookiesfrombrowser"] = (cookies_from_browser,)
                with _YDL(ydl_info_opts) as ydl:
                    info_quick = ydl.extract_info(url, download=False)
            except Exception:
                info_quick = {}
            if info_quick and is_duplicate(out_root, info_quick.get("title", ""), info_quick.get("artist", "")):
                print(f"Pominięto duplikat: {info_quick.get('title', url)}", flush=True)
                append_history({
                    "url": sanitize_url(url),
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
            "logger": _YdlLogger(),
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
            with _YDL(ydl_info_opts) as ydl:
                info = ydl.extract_info(url, download=False)
        except DownloadCancelled:
            raise
        except yt_dlp.utils.DownloadError as e:
            err_msg = redact_error_message(_format_download_error(sanitize_url(url), e))
            if _is_auth_required(err_msg):
                die(_t_error("error_auth_required", "pl"))
            die(f"Nie można pobrać informacji ze źródła: {redact_error_message(err_msg)}")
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
                    "url": sanitize_url(url),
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
                "url": sanitize_url(url),
                "title": info.get("title", ""),
                "artist": info.get("artist", ""),
                "format": media_format,
                "status": "downloaded",
                "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
            })
        except yt_dlp.utils.DownloadError as e:
            append_history({
                "url": sanitize_url(url),
                "title": info.get("title", ""),
                "artist": info.get("artist", ""),
                "format": media_format,
                "status": "error",
                "error": str(e),
                "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
            })
            err_msg = redact_error_message(_format_download_error(sanitize_url(url), e))
            if _is_auth_required(err_msg):
                die(_t_error("error_auth_required", "pl"))
            die(f"Błąd pobierania: {err_msg}")
    finally:
        ctx.cancel_event = None


def _YDL(*args, **kwargs):
    """Resolve yt_dlp.YoutubeDL through yt2mp3 so patch("yt2mp3.yt_dlp.YoutubeDL") works."""
    from yt2mp3 import yt_dlp as _ydlp_mod
    return _ydlp_mod.YoutubeDL(*args, **kwargs)


# Lazy imports to avoid circular import with yt2mp3.__init__
from yt2mp3.cover_service import (  # noqa: E402
    embed_cover_audio,
    embed_metadata_only,
    retag_file,
    cut_with_ffmpeg,
)
from yt2mp3.live_service import (  # noqa: E402
    record_live_stream,
    record_twitch_live_no_ads,
)
