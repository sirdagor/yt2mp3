# -*- coding: utf-8 -*-
"""
History repository: persistent download history (downloads.json) with locking.
Extracted from yt2mp3/__init__.py during PR 3 (decomposition).
"""

import json
import os
import threading
from pathlib import Path


def _get_history_file() -> Path:
    """Resolve the history file path from yt2mp3.HISTORY_FILE dynamically.

    This avoids circular import issues and ensures patch("yt2mp3.HISTORY_FILE")
    in tests works correctly.
    """
    from yt2mp3 import HISTORY_FILE

    return HISTORY_FILE


_HISTORY_LOCK = threading.Lock()


def append_history(record):
    """Adds a download record to the history file (downloads.json)."""
    try:
        history_file = _get_history_file()
        history_file.parent.mkdir(parents=True, exist_ok=True)
        with _HISTORY_LOCK:
            history = []
            if history_file.exists():
                try:
                    history = json.loads(history_file.read_text(encoding="utf-8"))
                    if not isinstance(history, list):
                        history = []
                except (json.JSONDecodeError, OSError):
                    history = []
            history.append(record)
            # Keep only the last 1000 records
            history = history[-1000:]
            history_file.write_text(
                json.dumps(history, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
    except OSError:
        pass


def load_history():
    """Loads download history from downloads.json."""
    try:
        history_file = _get_history_file()
        if history_file.exists():
            data = json.loads(history_file.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return data
    except (json.JSONDecodeError, OSError):
        pass
    return []
