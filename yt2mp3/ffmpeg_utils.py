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
    """Typowe flagi CREATE_NO_WINDOW dla subprocess na Windows."""
    if os.name == "nt":
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


def _ffmpeg_candidates():
    """Typowe lokalizacje ffmpeg na Windows, które mogą nie być w PATH."""
    candidates = [
        r"C:\ffmpeg\bin\ffmpeg.exe",
        r"C:\Program Files\ffmpeg\bin\ffmpeg.exe",
        r"C:\Program Files (x86)\ffmpeg\bin\ffmpeg.exe",
    ]
    # Narzędzia dostarczane przez Hermes (WindowsApps).
    hermes_base = Path("C:/Program Files/WindowsApps")
    if hermes_base.exists():
        for match in hermes_base.glob(
            "NousResearchInc.HermesAgent_*/app/resources/agent-payload/tools/ffmpeg-*/bin/ffmpeg.exe"
        ):
            candidates.append(str(match))
    # Domyślna lokalizacja winget (wersjonowane podfoldery).
    winget_base = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Packages"
    if winget_base.exists():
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


def download_thumbnail(info, out_dir, ffmpeg_path=None):
    """Pobiera miniaturę (okładkę) z YouTube i zwraca ścieżkę do pliku lub None."""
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
