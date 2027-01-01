# -*- coding: utf-8 -*-
"""
Live stream recording service.
Extracted from yt2mp3/__init__.py during PR 3 (decomposition).
"""

import subprocess
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from pathlib import Path
import http.client

from yt2mp3.security import validate_download_url, _NoRedirectHandler

import yt_dlp

from yt2mp3.ffmpeg_utils import _no_window_kwargs
from yt2mp3.spotify_utils import is_twitch_url
from yt2mp3.yt_dlp_utils import _is_video_format, _is_audio_format
from yt2mp3.metadata import safe_name
from yt2mp3.download_service import parse_m3u8_segments, _unique_output_path

# Import z powrotem z __init__.py (cykliczny import OK — odwołania tylko w ciałach funkcji)
from yt2mp3 import (
    DownloadCancelled,
    _is_cancelled,
    die,
)


# MAX manifest size: 5 MB; max segment size: 50 MB
_MAX_MANIFEST_BYTES = 5 * 1024 * 1024
_MAX_SEGMENT_BYTES = 50 * 1024 * 1024


def _fetch_with_validation(url, timeout=10, max_bytes=None):
    """Fetch *url* with scheme/host/IP validation, no redirects, and size cap.

    Returns the response body bytes, or None on any validation / network error.
    SEC-02: validates scheme, host, private IP; blocks redirects; caps size.
    """
    try:
        validate_download_url(url, allow_http=False, block_private_ip=True)
    except ValueError:
        return None

    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        opener = urllib.request.build_opener(_NoRedirectHandler)
        with opener.open(req, timeout=timeout) as resp:
            if max_bytes is not None:
                chunks = []
                total = 0
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > max_bytes:
                        return None
                    chunks.append(chunk)
                return b"".join(chunks)
            return resp.read()
    except (urllib.error.URLError, OSError, http.client.HTTPException):
        return None


def record_twitch_live_no_ads(stream_url, out_path, ffmpeg_bin, media_format="mp3"):
    """Records a Twitch LIVE stream, skipping twitch-stitched-ad ad segments.

    SEC-02 hardening:
    - Validates manifest URL scheme/host/IP before any network request
    - Validates every segment URL after urljoin() against the same guard
    - Size limits on manifest and each segment
    - No automatic redirect following
    """
    # Validate the manifest (stream) URL up front.
    if _fetch_with_validation(stream_url, timeout=10) is None:
        raise RuntimeError(f"Nieprawidłowy lub zablokowany URL manifestu: {stream_url}")

    cmd = [ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error", "-i", "pipe:0"]
    if _is_video_format(media_format):
        cmd += ["-c", "copy", "-movflags", "+faststart", str(out_path)]
    else:
        cmd += ["-vn", "-c:a", "libmp3lame", "-q:a", "0", str(out_path)]

    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            **_no_window_kwargs(),
        )
    except FileNotFoundError:
        raise RuntimeError(f"ffmpeg nie został znaleziony: {ffmpeg_bin}")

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
                # SEC-02: validate init URL too
                init_data = _fetch_with_validation(init_url, timeout=10, max_bytes=_MAX_MANIFEST_BYTES)
                if init_data is None:
                    continue
                try:
                    if proc.stdin and init_data:
                        proc.stdin.write(init_data)
                        proc.stdin.flush()
                        total_bytes += len(init_data)
                    init_sent = True
                except (BrokenPipeError, OSError):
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

                # SEC-02: validate each segment URL before fetching
                seg_data = _fetch_with_validation(seg_url, timeout=10, max_bytes=_MAX_SEGMENT_BYTES)
                if seg_data is None:
                    continue
                try:
                    if proc.stdin and seg_data:
                        proc.stdin.write(seg_data)
                        proc.stdin.flush()
                        total_bytes += len(seg_data)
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
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()

    if cancelled:
        raise DownloadCancelled("Zatrzymano nagrywanie transmisji na żywo.")

    return None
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

    try:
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
    except FileNotFoundError:
        raise RuntimeError(f"ffmpeg nie został znaleziony: {ffmpeg_bin}")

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
        raise RuntimeError(f"ffmpeg zakończył nagrywanie LIVE z kodem błędu {proc.returncode}.")
    return True
