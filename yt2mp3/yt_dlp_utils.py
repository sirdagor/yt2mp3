# -*- coding: utf-8 -*-
"""
Pure yt-dlp integration utilities: option builder and logger. Standalone - no
imports from other yt2mp3 modules.
"""

import yt_dlp

from yt2mp3.security import redact_cookiefile


# Audio formats supported by FFmpegExtractAudio.
AUDIO_FORMATS = {"mp3", "aac", "opus", "flac", "wav", "m4a"}

# Video formats supported by merge_output_format.
VIDEO_FORMATS = {"mp4", "mkv", "webm"}

ALL_FORMATS = AUDIO_FORMATS | VIDEO_FORMATS


class _YdlLogger:
    """Passes yt-dlp warnings and errors to output, suppressing debug noise."""

    def debug(self, msg):
        pass

    def warning(self, msg):
        print(f"UWAGA: {msg}", flush=True)

    def error(self, msg):
        print(f"BŁĄD yt-dlp: {msg}", flush=True)


def _is_audio_format(media_format: str) -> bool:
    return media_format.lower() in AUDIO_FORMATS


def _is_video_format(media_format: str) -> bool:
    return media_format.lower() in VIDEO_FORMATS


def _build_ydl_opts(outtmpl, media_format="mp3", ffmpeg_path=None, embed_thumbnail=False, metadata=None, proxy=None, user_agent=None, cookies_from_browser=None, cookiefile=None, **extra):
    """Builds yt_dlp.YoutubeDL options for the selected format (audio or video)."""
    media_format = (media_format or "mp3").lower()
    opts = {
        "outtmpl": outtmpl,
        "quiet": True,
        "no_warnings": False,
        "logger": _YdlLogger(),
        "progress_hooks": [],
        "postprocessor_hooks": [],
    }
    if proxy:
        opts["proxy"] = proxy
    if user_agent:
        opts["http_headers"] = {"User-Agent": user_agent}
    # Blokada auto-update yt-dlp — aplikacja nie nawiązuje połączeń sieciowych
    # poza pobieraniem mediów i metadanymi.
    opts["noupdate"] = True
    if cookies_from_browser:
        opts["cookiesfrombrowser"] = (cookies_from_browser,)
    if cookiefile:
        opts["cookiefile"] = cookiefile
    if _is_video_format(media_format):
        opts["format"] = "bestvideo+bestaudio/best"
        opts["merge_output_format"] = media_format
    else:
        # Default to audio (bestaudio + FFmpegExtractAudio).
        opts["format"] = "bestaudio/best"
        postprocessors = [{
            "key": "FFmpegExtractAudio",
            "preferredcodec": media_format,
            "preferredquality": "0",
        }]
        if embed_thumbnail:
            opts["writethumbnail"] = True
            postprocessors.append({"key": "EmbedThumbnail"})
        opts["postprocessors"] = postprocessors
    if ffmpeg_path:
        opts["ffmpeg_location"] = ffmpeg_path
    _ydl_opts_masked = dict(opts)
    if _ydl_opts_masked.get("http_headers"):
        _ydl_opts_masked["http_headers"] = {
            k: ("***" if k.lower() == "authorization" else v)
            for k, v in _ydl_opts_masked["http_headers"].items()
        }
    if _ydl_opts_masked.get("cookiesfrombrowser"):
        _ydl_opts_masked["cookiesfrombrowser"] = ("***" if isinstance(_ydl_opts_masked["cookiesfrombrowser"], tuple) else _ydl_opts_masked["cookiesfrombrowser"])
    if _ydl_opts_masked.get("cookiefile"):
        _ydl_opts_masked["cookiefile"] = redact_cookiefile(_ydl_opts_masked["cookiefile"])
    print(
        f"[ydl_opts] {_ydl_opts_masked}",
        flush=True,
    )
    opts.update(extra)
    return opts
