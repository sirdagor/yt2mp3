# -*- coding: utf-8 -*-
"""
Pure metadata logic: filename sanitization, time parsing, ID3 argument building,
metadata extraction from yt-dlp info dicts and YouTube descriptions.
No imports from other yt2mp3 modules — standalone utility module.
"""

import re
import html as html_lib

try:
    from yt_dlp.utils import sanitize_filename
except ImportError:  # pragma: no cover — tests stub yt_dlp before import
    def sanitize_filename(name, restricted=False):  # noqa: D401
        if not name:
            return "unknown"
        import re as _re
        name = _re.sub(r'[<>:\"/\\\\|?*]', "_", name).strip().strip(" .")
        return name or "unknown"


# ── Timestamp regex patterns (used by parse_description_timestamps) ──
TIMESTAMP_LEADING = re.compile(
    r"^\s*(?P<time>(?:\d{1,2}:)?\d{2}:\d{2})\s*(?:[-–—:|]?\s*)(?P<title>.+?)\s*$",
    re.MULTILINE,
)
TIMESTAMP_TRAILING = re.compile(
    r"^\s*(?P<title>.+?)\s*(?:[-–—:|]?\s*)?(?P<time>(?:\d{1,2}:)?\d{2}:\d{2})\s*$",
    re.MULTILINE,
)


def time_to_seconds(t):
    """Converts 'MM:SS' or 'HH:MM:SS' to seconds (int)."""
    parts = [int(p) for p in t.split(":")]
    if len(parts) == 3:
        return parts[0] * 3600 + parts[1] * 60 + parts[2]
    return parts[0] * 60 + parts[1]


def safe_name(name, max_len=150):
    """Safe filename: removes characters not allowed on Windows, truncates, cleans."""
    name = sanitize_filename(name or "unknown", restricted=True) or "unknown"
    name = name.strip().strip(" .")
    return name[:max_len] or "unknown"


def build_metadata_args(metadata):
    """Returns a list of ffmpeg -metadata arguments based on the metadata dict."""
    if not metadata:
        return []
    args = []
    mapping = {
        "title": "title",
        "artist": "artist",
        "album": "album",
        "genre": "genre",
        "date": "date",
        "year": "date",
        "composer": "composer",
        "comment": "comment",
        "track": "track",
    }
    for key, ffmpeg_key in mapping.items():
        val = metadata.get(key)
        if val is not None and str(val).strip():
            args += ["-metadata", f"{ffmpeg_key}={val}"]
    return args


def extract_metadata_from_info(info):
    """Extracts available metadata from yt-dlp info_dict and parses the YouTube description."""
    metadata = {}
    title = info.get("title") or ""
    description = info.get("description") or ""
    uploader = info.get("uploader") or ""
    upload_date = info.get("upload_date") or ""
    webpage_url = info.get("webpage_url") or ""

    # --- Basic fields from info_dict ---
    for key in ("title", "artist", "album", "genre", "composer"):
        val = info.get(key)
        if val:
            metadata[key] = val

    # release_year / release_date
    for key in ("release_year", "release_date"):
        val = info.get(key)
        if val:
            metadata["date"] = str(val)
            break

    # track number
    for key in ("track", "track_number", "playlist_index"):
        val = info.get(key)
        if val:
            metadata["track"] = str(val)
            break

    # --- Automatic YouTube description parsing ---
    desc_meta = _parse_description_metadata(description)
    for key, val in desc_meta.items():
        if key not in metadata or not metadata[key]:
            metadata[key] = val

    # --- Artist: fallback from title "Artist - Title" or from uploader ---
    if not metadata.get("artist"):
        if uploader and uploader.lower() not in ("youtube", "youtube music", "topic"):
            metadata["artist"] = uploader
        elif " - " in title:
            candidate = title.split(" - ", 1)[0].strip()
            if len(candidate) < 100:
                metadata["artist"] = candidate

    # --- Year: fallback from upload_date (YYYYMMDD -> YYYY) ---
    if not metadata.get("date") and upload_date:
        try:
            metadata["date"] = str(int(upload_date[:4]))
        except (ValueError, IndexError):
            pass

    # --- Comment: description or source URL ---
    if not metadata.get("comment"):
        if description:
            metadata["comment"] = description[:500].strip()
        elif webpage_url:
            metadata["comment"] = f"Source: {webpage_url}"

    return metadata


def _parse_description_metadata(description):
    """Parses the YouTube description for artist, album, genre, year."""
    metadata = {}
    if not description:
        return metadata

    lines = [line.strip() for line in description.splitlines() if line.strip()]

    # Key-value patterns: "Artist: ...", "Album: ...", "Genre: ...", "Year: ...", "Released: ..."
    kv_patterns = {
        "artist": r"(?:artist|wykonawca|artysta)\s*[:=]\s*(.+)",
        "album": r"(?:album|płyta)\s*[:=]\s*(.+)",
        "genre": r"(?:genre|gatunek|styl)\s*[:=]\s*(.+)",
        "date": r"(?:year|rok|released|wydany|premiera)\s*[:=]\s*(\d{4})",
        "comment": r"(?:comment|opis)\s*[:=]\s*(.+)",
    }
    for key, pattern in kv_patterns.items():
        for line in lines:
            m = re.search(pattern, line, re.IGNORECASE)
            if m:
                val = m.group(1).strip().strip('"').strip("'")
                if val:
                    metadata[key] = val
                    break

    # Rok z copyright: "℗ 2024 Label" lub "© 2024"
    if "date" not in metadata:
        for line in lines:
            m = re.search(r"[℗©]\s*(\d{4})", line)
            if m:
                metadata["date"] = m.group(1)
                break

    # Artist from lines like "Artist - Title" if description starts with such a line
    if "artist" not in metadata and lines:
        first_line = lines[0]
        if " - " in first_line and len(first_line) < 150:
            candidate = first_line.split(" - ", 1)[0].strip()
            if len(candidate) < 100:
                metadata["artist"] = candidate

    return metadata


def merge_metadata(info_metadata, user_metadata):
    """Merges yt-dlp metadata with user-provided metadata (user takes priority)."""
    merged = dict(info_metadata)
    for key, val in (user_metadata or {}).items():
        if val is not None and str(val).strip():
            merged[key] = val
    return merged


def parse_description_timestamps(description):
    """Parses MM:SS / HH:MM:SS from video description and returns a sorted list of (seconds, title)."""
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
