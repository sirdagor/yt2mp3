# -*- coding: utf-8 -*-
"""
Pure platform / source detection and Spotify integration: URL classification,
Spotify resource typing, spotdl discovery, HTML metadata parsing, and
Twitch/YouTube Mix detection. Standalone — no imports from other yt2mp3 modules.
"""

import html as html_lib
import importlib.util
import json
import re
import shutil
import urllib.error
import urllib.parse
import urllib.request


def is_spotify_url(url):
    """Returns True if the URL belongs to Spotify (HTTP link or spotify: URI)."""
    raw = (url or "").strip()
    if raw.lower().startswith("spotify:"):
        return True
    try:
        host = urllib.parse.urlparse(raw).netloc.lower()
    except ValueError:
        return False
    return host in {"open.spotify.com", "play.spotify.com", "spotify.link"}


def is_twitch_url(url):
    """Returns True if the URL belongs to Twitch (VOD, clip, live stream or collection)."""
    try:
        host = urllib.parse.urlparse((url or "").strip()).netloc.lower()
    except ValueError:
        return False
    return host in {"twitch.tv", "www.twitch.tv", "m.twitch.tv", "clips.twitch.tv"}


def is_youtube_mix_with_video(url):
    """Returns True if the URL points to a specific video in an auto Mix (list=RD...)."""
    try:
        query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
    except ValueError:
        return False
    video_ids = query.get("v", [])
    list_ids = query.get("list", [])
    return bool(video_ids and any(lid.startswith("RD") for lid in list_ids))


def get_spotify_resource_type(url):
    """Recognizes Spotify resource type ('track', 'playlist', 'album', 'artist', 'unknown')."""
    raw = (url or "").strip()
    if raw.lower().startswith("spotify:"):
        parts = raw.split(":")
        return parts[1].lower() if len(parts) >= 2 else "unknown"
    try:
        parts = [p for p in urllib.parse.urlparse(raw).path.split("/") if p]
    except ValueError:
        return "unknown"
    # Skips optional language prefix e.g. /intl-pl/track/...
    for part in parts:
        low = part.lower()
        if low in {"track", "playlist", "album", "artist", "episode", "show"}:
            return low
    return "unknown"


def find_spotdl_command():
    """Returns the spotdl launch command if available, or None."""
    if shutil.which("spotdl") is not None:
        return ["spotdl"]
    if importlib.util.find_spec("spotdl") is not None:
        return [__import__("sys").executable, "-m", "spotdl"]
    return None


def parse_spotify_track_html(page_html):
    """Extracts (artist, title) from Spotify track page HTML."""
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
            by_match = re.match(
                r"^(?P<title>.+?)\s+-\s+.*?\bby\s+(?P<artist>.+)$",
                raw_title,
                re.IGNORECASE,
            )
            if by_match:
                title = title or by_match.group("title").strip()
                artist = artist or by_match.group("artist").strip()
            elif not title:
                title = raw_title

    return artist, title


def fetch_spotify_track_metadata(url):
    """Fetches (artist, title, resolved_url) for a single Spotify track."""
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


def _format_download_error(url, err):
    """Returns a readable error message for yt_dlp.utils.DownloadError.

    Strips query strings from URLs in the error message to avoid leaking
    session tokens or other sensitive parameters in logs/GUI.
    """
    msg = str(err)
    # Usuń query string z URL-i w komunikacie błędu (prywatność: brak tokenów w logach).
    import re as _re
    msg = _re.sub(
        r"([a-zA-Z][a-zA-Z0-9+.-]*://[^?\s'\"<>]*)\?[^\s'\"<>]*",
        r"\1[query stripped]",
        msg,
    )
    low = msg.lower()
    if is_twitch_url(url) and any(
        token in low for token in ("subscriber-only", "sub-only", "only available to subscribers")
    ):
        return (
            "This Twitch content is subscriber-only (sub-only) "
            "and cannot be downloaded without authorization."
        )
    return msg
