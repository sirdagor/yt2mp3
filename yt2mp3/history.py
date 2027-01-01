# -*- coding: utf-8 -*-
"""
Pure history / duplicate-detection logic: folder constants, User-Agent rotation,
and duplicate file detection. Standalone — no imports from other yt2mp3 modules
except ``metadata`` for ``safe_name``.

``HISTORY_FILE``, ``append_history`` and ``load_history`` live in ``yt2mp3/__init__.py``,
because tests patch ``yt2mp3.HISTORY_FILE`` and functions must use the same global object.
"""

import os
from pathlib import Path

from yt2mp3.metadata import safe_name


def get_default_out_dir() -> Path:
    """Resolve default output directory.

    Priority:
      1. YT2MP3_OUT_DIR environment variable
      2. User data directory (~/.yt2mp3)
    """
    env_val = os.environ.get("YT2MP3_OUT_DIR")
    if env_val:
        return Path(env_val)
    return Path.home() / ".yt2mp3"


DEFAULT_OUT = get_default_out_dir()
TEMP_SUBDIR = ".tmp"

USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:121.0) Gecko/20100101 Firefox/121.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.2 Safari/605.1.15",
]

# List (description, User-Agent string) for GUI. None means "random / rotation".
USER_AGENTS_DESCRIBED = [
    ("Losowy (rotacja)", None),
    ("Chrome (Windows)", USER_AGENTS[0]),
    ("Chrome (macOS)", USER_AGENTS[1]),
    ("Chrome (Linux)", USER_AGENTS[2]),
    ("Firefox (Windows)", USER_AGENTS[3]),
    ("Safari (macOS)", USER_AGENTS[4]),
]


def get_user_agent_for_label(label):
    """Returns the User-Agent string for the description from the USER_AGENTS_DESCRIBED list.
    For 'Losowy (rotacja)' returns None (backend will apply rotate_user_agent())."""
    for desc, ua in USER_AGENTS_DESCRIBED:
        if desc == label:
            return ua
    # Backward compatibility: if label is a raw UA string, return it as is.
    return label


def resolve_user_agent_value(stored_value):
    """Resolves the stored user agent to a string for backend use.
    None or empty string means rotation."""
    if stored_value is None or stored_value == "":
        return None
    # Check if this is a description from the list
    ua = get_user_agent_for_label(stored_value)
    return ua

_user_agent_index = 0


def rotate_user_agent():
    """Returns the next User-Agent from the list (rotation)."""
    global _user_agent_index
    ua = USER_AGENTS[_user_agent_index % len(USER_AGENTS)]
    _user_agent_index += 1
    return ua


def is_duplicate(out_root, title, artist):
    """Checks if a file with the given title/artist already exists in the destination folder."""
    stem = safe_name(title)
    if artist:
        stem = safe_name(f"{artist} - {title}")
    # Check MP3 and MP4
    for ext in ("mp3", "mp4"):
        if (out_root / f"{stem}.{ext}").exists():
            return True
        # Also check with numbering (1), (2) etc.
        for i in range(1, 10):
            if (out_root / f"{stem} ({i}).{ext}").exists():
                return True
    return False
