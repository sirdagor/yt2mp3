# -*- coding: utf-8 -*-
"""
Cover / metadata embedding service.
Extracted from yt2mp3/__init__.py during PR 3 (decomposition).
"""

import os
import subprocess
import tempfile
from pathlib import Path

from yt2mp3.metadata import build_metadata_args, safe_name
from yt2mp3.ffmpeg_utils import _no_window_kwargs

# Import z powrotem z __init__.py (cykliczny import OK — odwołania tylko w ciałach funkcji)
from yt2mp3 import die, _check_cancelled


def _secure_temp_path(suffix: str, prefix: str = "yt2mp3_") -> Path:
    """Create a unique, unpredictable temp file path in the system temp dir.

    Uses mkstemp (O_EXCL) to avoid symlink / predictable-name attacks.
    Caller owns the fd and must close/unlink it.
    """
    fd, tmp_name = tempfile.mkstemp(suffix=suffix, prefix=prefix, dir=tempfile.gettempdir())
    os.close(fd)
    return Path(tmp_name)


def _atomic_replace(src: Path, dst: Path) -> None:
    """Atomically replace *dst* with *src* after verifying *dst* is not a symlink.

    Raises FileExistsError if *dst* is a symlink (refuse to follow it).
    """
    if dst.is_symlink():
        raise FileExistsError(f"Odmowa nadpisania symlinku: {dst}")
    os.replace(str(src), str(dst))


def embed_cover_audio(audio_path, cover_path, ffmpeg_path=None, normalize=False, metadata=None):
    """Adds cover as ID3 attachment and optionally normalizes loudness via ffmpeg.

    Writes to the system temp directory to avoid write failures on network/external drives.
    """
    audio_path = Path(audio_path)
    ffmpeg_bin = ffmpeg_path or "ffmpeg"
    tmp_path = _secure_temp_path(suffix=".mp3", prefix="yt2mp3_cover_")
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
        cmd += ['-metadata:s:v', "title=\\\"Album cover\\\""]
        cmd += ['-metadata:s:v', "comment=\\\"Cover (front)\\\""]
    cmd += ["-id3v2_version", "3"]
    cmd += [str(tmp_path)]
    try:
        result = subprocess.run(cmd, **_no_window_kwargs(), capture_output=True, text=True)
    except FileNotFoundError:
        raise RuntimeError(f"ffmpeg nie został znaleziony: {ffmpeg_bin}")
    if result.returncode != 0:
        err = result.stderr.strip() or result.stdout.strip() or f"kod {result.returncode}"
        raise subprocess.CalledProcessError(
            result.returncode, cmd, output=result.stdout, stderr=err
        )
    if tmp_path.exists():
        try:
            _atomic_replace(tmp_path, audio_path)
        except FileExistsError as e:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise subprocess.CalledProcessError(
                1, cmd, stderr=str(e)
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
    import shutil

    path = Path(path)
    ffmpeg_bin = ffmpeg_path or "ffmpeg"
    tmp_path = _secure_temp_path(suffix=path.suffix, prefix="yt2mp3_meta_")
    cmd = [ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error"]
    cmd += ["-i", str(path)]
    cmd += ["-c", "copy"]
    cmd += build_metadata_args(metadata or {})
    cmd += ["-id3v2_version", "3"]
    cmd += [str(tmp_path)]
    try:
        result = subprocess.run(cmd, **_no_window_kwargs(), capture_output=True, text=True)
    except FileNotFoundError:
        raise RuntimeError(f"ffmpeg nie został znaleziony: {ffmpeg_bin}")
    if result.returncode != 0:
        err = result.stderr.strip() or result.stdout.strip() or f"kod {result.returncode}"
        raise subprocess.CalledProcessError(
            result.returncode, cmd, output=result.stdout, stderr=err
        )
    if tmp_path.exists():
        try:
            _atomic_replace(tmp_path, path)
        except FileExistsError as e:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise subprocess.CalledProcessError(
                1, cmd, stderr=str(e)
            )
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
        tmp_path = _secure_temp_path(suffix=path.suffix, prefix="yt2mp3_norm_")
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
            raise RuntimeError(f"ffmpeg nie został znaleziony: {ffmpeg_bin}")
        if result.returncode != 0:
            err = result.stderr.strip() or result.stdout.strip() or f"kod {result.returncode}"
            raise subprocess.CalledProcessError(
                result.returncode, cmd, output=result.stdout, stderr=err
            )
        if tmp_path.exists():
            try:
                _atomic_replace(tmp_path, path)
            except FileExistsError as e:
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass
                raise subprocess.CalledProcessError(
                    1, cmd, stderr=str(e)
                )
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass

    # 3) Optional cover (requires video stream re-encoding)
    if cover_path and Path(cover_path).exists():
        tmp_path = _secure_temp_path(suffix=path.suffix, prefix="yt2mp3_retag_cover_")
        cmd = [
            ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error",
            "-i", str(path),
            "-i", str(cover_path),
            "-map", "0:a", "-map", "1:v",
            "-c:a", "libmp3lame", "-q:a", "0",
            "-c:v", "copy",
            "-id3v2_version", "3",
            '-metadata:s:v', "title=\\\"Album cover\\\"",
            '-metadata:s:v', "comment=\\\"Cover (front)\\\"",
        ]
        cmd += build_metadata_args(metadata or {})
        cmd += [str(tmp_path)]
        try:
            result = subprocess.run(cmd, **_no_window_kwargs(), capture_output=True, text=True)
        except FileNotFoundError:
            raise RuntimeError(f"ffmpeg nie został znaleziony: {ffmpeg_bin}")
        if result.returncode != 0:
            err = result.stderr.strip() or result.stdout.strip() or f"kod {result.returncode}"
            raise subprocess.CalledProcessError(
                result.returncode, cmd, output=result.stdout, stderr=err
            )
        if tmp_path.exists():
            try:
                _atomic_replace(tmp_path, path)
            except FileExistsError as e:
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass
                raise subprocess.CalledProcessError(
                    1, cmd, stderr=str(e)
                )
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass

    return path


def cut_with_ffmpeg(full_path, segments, out_dir, ffmpeg_path=None, cover_path=None, normalize=False, metadata=None):
    """Cuts a downloaded audio file into per-segment MP3s based on description timestamps."""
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
            cmd += ['-metadata:s:v', "title=\\\"Album cover\\\""]
            cmd += ['-metadata:s:v', "comment=\\\"Cover (front)\\\""]
        cmd += ["-id3v2_version", "3"]
        cmd += [str(out_path)]
        subprocess.run(cmd, check=True, **_no_window_kwargs())
