# -*- coding: utf-8 -*-
"""
Pure FFmpeg / file-system utilities: ffmpeg location discovery, no-window
subprocess kwargs, and thumbnail download. Standalone — no imports from other
yt2mp3 modules.
"""

import os
import shutil
import subprocess
from pathlib import Path
import urllib.request
import urllib.error
import http.client

from yt2mp3.security import validate_download_url, redact_error_message


def _no_window_kwargs():
    """Common CREATE_NO_WINDOW flags for subprocess on Windows."""
    if os.name == "nt":
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


def _ffmpeg_candidates():
    """Typical ffmpeg locations on Windows that may not be in PATH.

    SEC-06: does NOT search the Hermes agent directory by default.
    Only well-known, user-installed locations are checked.
    """
    candidates = [
        r"C:\ffmpeg\bin\ffmpeg.exe",
        r"C:\Program Files\ffmpeg\bin\ffmpeg.exe",
        r"C:\Program Files (x86)\ffmpeg\bin\ffmpeg.exe",
    ]
    # Default winget location (versioned subfolders).
    winget_base = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Packages"
    if winget_base.exists():
        for match in winget_base.rglob("ffmpeg.exe"):
            candidates.append(str(match))
    return candidates


def find_ffmpeg():
    """Returns the path to ffmpeg.exe or None if not found.

    Resolution order:
    1) YT2MP3_FFMPEG env var (explicit user override)
    2) ffmpeg in PATH
    3) Typical disk locations
    4) Native `where ffmpeg.exe`

    SEC-06: does not search the Hermes agent directory unless explicitly
    pointed via YT2MP3_FFMPEG.
    """
    # 0) Explicit user override via env var
    env_ffmpeg = os.environ.get("YT2MP3_FFMPEG")
    if env_ffmpeg and Path(env_ffmpeg).exists():
        return env_ffmpeg

    # 1) Already in PATH
    which = shutil.which("ffmpeg")
    if which:
        return which

    # 2) Typical disk locations
    for cand in _ffmpeg_candidates():
        if Path(cand).exists():
            return cand

    # 3) Fallback: native `where ffmpeg.exe`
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


# MAX thumbnail size: 2 MB (prevents zip-bomb / oversized thumbnail abuse)
_MAX_THUMBNAIL_BYTES = 2 * 1024 * 1024


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Redirect handler that raises on any redirect (no auto-follow)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(
            newurl, code, f"Redirect to {newurl} blocked (no redirects allowed)", headers, fp
        )


def download_thumbnail(info, out_dir, ffmpeg_path=None):
    """Downloads a thumbnail (cover) from YouTube and returns the file path or None.

    SEC-01 hardening:
    - Requires https:// scheme (rejects http://, file://, data://, etc.)
    - Blocks private / loopback / link-local / multicast hosts (after DNS resolution)
    - No automatic redirect following (each hop would need re-validation)
    - Hard size limit on downloaded stream (chunked read, aborts over limit)
    """
    thumb_url = info.get("thumbnail")
    if not thumb_url:
        return None

    # Validate scheme + host + IP before any network access.
    try:
        validate_download_url(thumb_url, allow_http=False, block_private_ip=True)
    except ValueError:
        return None

    video_id = info.get("id") or "cover"
    out_path = Path(out_dir) / f"cover_{video_id}.jpg"

    try:
        req = urllib.request.Request(
            thumb_url,
            headers={"User-Agent": "Mozilla/5.0"},
        )
        opener = urllib.request.build_opener(_NoRedirectHandler)
        with opener.open(req, timeout=15) as resp:
            # Stream-read with hard size cap to avoid unbounded memory usage.
            chunks = []
            total = 0
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                total += len(chunk)
                if total > _MAX_THUMBNAIL_BYTES:
                    return None
                chunks.append(chunk)
            data = b"".join(chunks)
        out_path.write_bytes(data)
        return out_path
    except (urllib.error.URLError, OSError, http.client.HTTPException):
        return None
