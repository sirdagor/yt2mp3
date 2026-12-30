# -*- coding: utf-8 -*-
"""
Pure yt-dlp integration utilities: option builder and logger. Standalone — no
imports from other yt2mp3 modules.
"""

import yt_dlp


class _YdlLogger:
    """Przekazuje ostrzeżenia i błędy yt-dlp na wyjście, wyciszając szum debug."""

    def debug(self, msg):
        pass

    def warning(self, msg):
        print(f"UWAGA: {msg}", flush=True)

    def error(self, msg):
        print(f"BŁĄD yt-dlp: {msg}", flush=True)


def _build_ydl_opts(outtmpl, media_format="mp3", ffmpeg_path=None, embed_thumbnail=False, metadata=None, proxy=None, user_agent=None, **extra):
    """Buduje opcje yt_dlp.YoutubeDL dla wybranego formatu ('mp3' lub 'mp4')."""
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
