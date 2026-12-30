# -*- coding: utf-8 -*-
"""
Pure history / duplicate-detection logic: folder constants, User-Agent rotation,
and duplicate file detection. Standalone — no imports from other yt2mp3 modules
except ``metadata`` for ``safe_name``.

``HISTORY_FILE``, ``append_history`` i ``load_history`` żyją w ``yt2mp3/__init__.py``,
bo testy patchują ``yt2mp3.HISTORY_FILE`` i funkcje muszą korzystać z tego samego
globalnego obiektu.
"""

import os
from pathlib import Path

from yt2mp3.metadata import safe_name

DEFAULT_OUT = Path("C:/AI/mp3")
TEMP_SUBDIR = ".tmp"

USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:121.0) Gecko/20100101 Firefox/121.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.2 Safari/605.1.15",
]

# Lista (opis, ciąg User-Agent) dla GUI. None oznacza "losowy / rotacja".
USER_AGENTS_DESCRIBED = [
    ("Losowy (rotacja)", None),
    ("Chrome (Windows)", USER_AGENTS[0]),
    ("Chrome (macOS)", USER_AGENTS[1]),
    ("Chrome (Linux)", USER_AGENTS[2]),
    ("Firefox (Windows)", USER_AGENTS[3]),
    ("Safari (macOS)", USER_AGENTS[4]),
]


def get_user_agent_for_label(label):
    """Zwraca ciąg User-Agent dla opisu z listy USER_AGENTS_DESCRIBED.
    Dla 'Losowy (rotacja)' zwraca None (backend zastosuje rotate_user_agent())."""
    for desc, ua in USER_AGENTS_DESCRIBED:
        if desc == label:
            return ua
    # Backward compatibility: jeśli label to raw ciąg UA, zwróć go jak jest.
    return label


def resolve_user_agent_value(stored_value):
    """Rozwiązuje przechowywany użytkownik agent na ciąg do użycia przez backend.
    None lub pusty ciąg oznacza rotację."""
    if stored_value is None or stored_value == "":
        return None
    # Sprawdź czy to opis z listy
    ua = get_user_agent_for_label(stored_value)
    return ua

_user_agent_index = 0


def rotate_user_agent():
    """Zwraca kolejny User-Agent z listy (rotacja)."""
    global _user_agent_index
    ua = USER_AGENTS[_user_agent_index % len(USER_AGENTS)]
    _user_agent_index += 1
    return ua


def is_duplicate(out_root, title, artist):
    """Sprawdza czy plik o danym tytule/artyście już istnieje w folderze docelowym."""
    stem = safe_name(title)
    if artist:
        stem = safe_name(f"{artist} - {title}")
    # Sprawdź MP3 i MP4
    for ext in ("mp3", "mp4"):
        if (out_root / f"{stem}.{ext}").exists():
            return True
        # Sprawdź też z numeracją (1), (2) itp.
        for i in range(1, 10):
            if (out_root / f"{stem} ({i}).{ext}").exists():
                return True
    return False
