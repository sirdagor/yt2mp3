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


def _no_window_kwargs():
    """Common CREATE_NO_WINDOW flags for subprocess on Windows."""
    if os.name == "nt":
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


def _ffmpeg_candidates():
    """Typical ffmpeg locations on Windows that may not be in PATH."""
    candidates = [
        r"C:\ffmpeg\bin\ffmpeg.exe",
        r"C:\Program Files\ffmpeg\bin\ffmpeg.exe",
        r"C:\Program Files (x86)\ffmpeg\bin\ffmpeg.exe",
    ]
    # Tools provided by Hermes (WindowsApps).
    hermes_base = Path("C:/Program Files/WindowsApps")
    if hermes_base.exists():
        for match in hermes_base.glob(
            "NousResearchInc.HermesAgent_*/app/resources/agent-payload/tools/ffmpeg-*/bin/ffmpeg.exe"
        ):
            candidates.append(str(match))
    # Default winget location (versioned subfolders).
    winget_base = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Packages"
    if winget_base.exists():
        for match in winget_base.rglob("ffmpeg.exe"):
            candidates.append(str(match))
    return candidates


def find_ffmpeg():
    """Returns the path to ffmpeg.exe or None if not found."""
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


def download_thumbnail(info, out_dir, ffmpeg_path=None):
    """Downloads a thumbnail (cover) from YouTube and returns the file path or None."""
    thumb_url = info.get("thumbnail")
    if not thumb_url:
        return None
    video_id = info.get("id") or "cover"
    out_path = Path(out_dir) / f"cover_{video_id}.jpg"
    try:
        req = urllib.request.Request(thumb_url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = resp.read()
        out_path.write_bytes(data)
        return out_path
    except (urllib.error.URLError, OSError):
        return None
