#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
yt2mp3_gui.py
Modern desktop GUI (tkinter/ttk) for yt2mp3 — works on Windows and Linux.
The yt2mp3 backend is embedded directly via import (also works as a .exe via PyInstaller).
Supports YouTube, Spotify, Twitch, Kick, Vimeo, Facebook, Instagram and hundreds of other services via yt-dlp.

Usage:
    python yt2mp3_gui.py
"""

from contextlib import redirect_stderr, redirect_stdout
import json
import os
import re
import subprocess
import sys
import threading
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import yt2mp3
from yt2mp3.history import (  # noqa: E402
    USER_AGENTS_DESCRIBED,
    get_user_agent_for_label,
    resolve_user_agent_value,
)


def get_app_dir():
    """Returns the application directory (next to .exe in PyInstaller or next to the script)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


CONFIG_FILE = get_app_dir() / "yt2mp3_config.json"

PROGRESS_RE = re.compile(
    r"^\[download\]\s+(?P<pct>\d+(?:\.\d+)?)%\s+of\s+(?P<total>\S+)\s+"
    r"at\s+(?P<speed>\S+)\s+ETA\s+(?P<eta>\S+)\s+(?P<file>.+?)\s*$"
)
LIVE_PROGRESS_RE = re.compile(
    r"^\[download\]\s+LIVE\s+(?P<downloaded>\S+)\s+at\s+(?P<speed>\S+)\s+(?P<file>.+?)\s*$"
)
ITEM_RE = re.compile(r"^\[item\]\s+(?P<idx>\d+)/(?P<total>\d+)(?:\s+(?P<name>.+))?\s*$")

PALETTE = {
    "bg": "#0f172a",
    "card": "#1e293b",
    "border": "#334155",
    "input_bg": "#0b1220",
    "fg": "#f8fafc",
    "muted": "#94a3b8",
    "accent": "#e11d48",
    "accent_hover": "#f43f5e",
    "accent_disabled": "#475569",
    "secondary": "#334155",
    "secondary_hover": "#475569",
    "info": "#38bdf8",
    "success": "#4ade80",
    "warning": "#fbbf24",
    "error": "#f87171",
}

LIGHT_PALETTE = {
    "bg": "#f1f5f9",
    "card": "#ffffff",
    "border": "#cbd5e1",
    "input_bg": "#f8fafc",
    "fg": "#0f172a",
    "muted": "#64748b",
    "accent": "#dc2626",
    "accent_hover": "#ef4444",
    "accent_disabled": "#94a3b8",
    "secondary": "#e2e8f0",
    "secondary_hover": "#cbd5e1",
    "info": "#0284c7",
    "success": "#15803d",
    "warning": "#b45309",
    "error": "#b91c1c",
}

# ── GUI translations (en / es / pl) ──
TRANSLATIONS = {
    "en": {
        "app_title": "YT2MP3 — Download audio/video from any service (yt-dlp)",
        "app_subtitle": "Download audio (MP3) or video (MP4) from any service supported by yt-dlp",
        "badge_ready": "Ready",
        "url_label": "Source (YouTube / Spotify / Twitch / Kick / any yt-dlp service)",
        "url_paste": "Paste",
        "url_clear": "Clear",
        "mode_label": "Link mode:",
        "mode_auto": "Auto (playlists whole, Mix as 1 track)",
        "mode_single": "1 track only (--no-playlist)",
        "mode_playlist": "Full playlist / Mix (--playlist)",
        "format_label": "Format:",
        "fmt_mp3": "Audio (MP3)",
        "fmt_aac": "Audio (AAC)",
        "fmt_opus": "Audio (OPUS)",
        "fmt_flac": "Audio (FLAC)",
        "fmt_wav": "Audio (WAV)",
        "fmt_m4a": "Audio (M4A)",
        "fmt_mp4": "Video (MP4)",
        "fmt_mkv": "Video (MKV)",
        "fmt_webm": "Video (WebM)",
        "opt_cover": "Embed cover (ID3)",
        "opt_norm": "Normalize loudness (loudnorm)",
        "workers_enable": "Use threads for playlists",
        "cookies_browser": "Cookies from browser:",
        "cookies_browser_enable": "Use cookies from browser",
        "cookies_file": "Cookies file:",
        "cookies_browse": "Browse…",
        "folder_label": "Destination folder",
        "folder_browse": "Browse…",
        "folder_open": "Open folder",
        "btn_download": "Download {fmt}",
        "btn_stop": "Stop",
        "btn_clear_logs": "Clear logs",
        "theme_dark": "☀️ Light",
        "theme_light": "🌙 Dark",
        "status_placeholder": "Paste a link and click “Download”.",
        "status_analyzing": "Analyzing URL…",
        "status_downloading": "Downloading…",
        "log_header": "Event log",
        "log_success_download": "Download completed successfully.",
        "log_error_download": "Download failed (code {rc}). See event log above.",
        "dialog_warning_url": "Paste a YouTube, Spotify, Twitch, Kick or any yt-dlp URL.",
        "dialog_warning_folder": "Choose a destination folder.",
        "dialog_error_title": "Error",
        "dialog_error_cli": "Download failed with error (code {rc}). See the event log.",
        "dialog_success_title": "Success",
        "dialog_success_msg": "Download completed successfully.",
        "dialog_exit": "Download in progress. Quit anyway?",
        "msg_start": ">>> Start: {url}",
        "msg_folder": ">>> Folder: {out} | Mode: {mode} | Format: {fmt} | Cover: {cover} | Normalize: {norm}",
        "status_item": "File {idx} of {total}",
        "status_live": "LIVE • {downloaded} • {speed} • {file}",
        "badge_live": "LIVE",
        "badge_stopped": "Stopped",
        "msg_stopped": "Download stopped by user.",
        "meta_artist": "Artist",
        "meta_album": "Album",
        "meta_genre": "Genre",
        "meta_year": "Year",
        "meta_comment": "Comment",
        "use_metadata": "Add metadata",
        "proxy_label": "Proxy",
        "proxy_help": "Serwer proxy (np. http://127.0.0.1:8080)",
        "use_proxy": "Użyj proxy",
        "use_user_agent": "Use User-Agent",
        "user_agent_label": "User-Agent",
        "user_agent_help": "Niestandardowy User-Agent (puste = rotacja)",
        "skip_existing": "Pomiń istniejące pliki",
        "workers": "Wątki:",
        "workers_enable": "Użyj wątków dla playlisty",
        "cookies_browser": "Ciasteczka z przeglądarki:",
        "cookies_browser_enable": "Użyj ciasteczek z przeglądarki",
        "cookies_file": "Plik cookies.txt:",
        "cookies_browse": "Przeglądaj…",
        "retag": "Retaguj istniejący plik",
        "history_tab": "Historia",
        "history_empty": "Brak historii pobrań",
        "history_clear": "Wyczyść historię",
        "history_export": "Eksportuj CSV",
    },
    "es": {
        "app_title": "YT2MP3 — Descargar audio/video de cualquier servicio (yt-dlp)",
        "app_subtitle": "Descargar audio (MP3) o video (MP4) de cualquier servicio compatible con yt-dlp",
        "badge_ready": "Listo",
        "url_label": "Origen (YouTube / Spotify / Twitch / Kick / cualquier servicio yt-dlp)",
        "url_paste": "Pegar",
        "url_clear": "Limpiar",
        "mode_label": "Modo de enlace:",
        "mode_auto": "Auto (listas completas, Mix como 1 pista)",
        "mode_single": "Solo 1 pista (--no-playlist)",
        "mode_playlist": "Lista completa / Mix (--playlist)",
        "format_label": "Formato:",
        "fmt_mp3": "Audio (MP3)",
        "fmt_aac": "Audio (AAC)",
        "fmt_opus": "Audio (OPUS)",
        "fmt_flac": "Audio (FLAC)",
        "fmt_wav": "Audio (WAV)",
        "fmt_m4a": "Audio (M4A)",
        "fmt_mp4": "Video (MP4)",
        "fmt_mkv": "Video (MKV)",
        "fmt_webm": "Video (WebM)",
        "opt_cover": "Insertar portada (ID3)",
        "opt_norm": "Normalizar volumen (loudnorm)",
        "folder_label": "Carpeta de destino",
        "folder_browse": "Examinar…",
        "folder_open": "Abrir carpeta",
        "btn_download": "Descargar {fmt}",
        "btn_stop": "Detener",
        "btn_clear_logs": "Limpiar registros",
        "theme_dark": "☀️ Claro",
        "theme_light": "🌙 Oscuro",
        "status_placeholder": "Pegue un enlace y haga clic en “Descargar”.",
        "status_analyzing": "Analizando URL…",
        "status_downloading": "Descargando…",
        "log_header": "Registro de eventos",
        "log_success_download": "Descarga completada correctamente.",
        "log_error_download": "Descarga fallida (código {rc}). Vea el registro de eventos de arriba.",
        "dialog_warning_url": "Pegue una URL de YouTube, Spotify, Twitch, Kick o cualquier servicio yt-dlp.",
        "dialog_warning_folder": "Elija una carpeta de destino.",
        "dialog_error_title": "Error",
        "dialog_error_cli": "Descarga falló con error (código {rc}). Vea el registro de eventos.",
        "dialog_success_title": "Éxito",
        "dialog_success_msg": "Descarga completada correctamente.",
        "dialog_exit": "Descarga en curso. ¿Salir de todas formas?",
        "msg_start": ">>> Inicio: {url}",
        "msg_folder": ">>> Carpeta: {out} | Modo: {mode} | Formato: {fmt} | Portada: {cover} | Normalizar: {norm}",
        "status_item": "Archivo {idx} de {total}",
        "status_live": "EN VIVO • {downloaded} • {speed} • {file}",
        "badge_live": "EN VIVO",
        "badge_stopped": "Detenido",
        "msg_stopped": "Descarga detenida por el usuario.",
        "meta_artist": "Artista",
        "meta_album": "Álbum",
        "meta_genre": "Género",
        "meta_year": "Año",
        "meta_comment": "Comentario",
        "use_metadata": "Añadir metadatos",
        "proxy_label": "Proxy",
        "proxy_help": "Servidor proxy (ej. http://127.0.0.1:8080)",
        "use_proxy": "Usar proxy",
        "use_user_agent": "Usar User-Agent",
        "user_agent_label": "User-Agent",
        "user_agent_help": "User-Agent personalizado (vacío = rotación)",
        "skip_existing": "Omitir archivos existentes",
        "workers_enable": "Usar hilos para listas de reproducción",
        "cookies_browser": "Cookies del navegador:",
        "cookies_browser_enable": "Usar cookies del navegador",
        "cookies_file": "Archivo cookies.txt:",
        "cookies_browse": "Examinar…",
        "retag": "Retaggear archivo existente",
        "history_tab": "Historial",
        "history_empty": "Sin historial de descargas",
        "history_clear": "Limpiar historial",
        "history_export": "Exportar CSV",
    },
    "pl": {
        "app_title": "YT2MP3 — Pobieranie audio/wideo z dowolnego serwisu (yt-dlp)",
        "app_subtitle": "Pobieranie audio (MP3) lub wideo (MP4) z dowolnego serwisu obsługiwanego przez yt-dlp",
        "badge_ready": "Gotowy",
        "url_label": "Źródło (YouTube / Spotify / Twitch / Kick / dowolny serwis yt-dlp)",
        "url_paste": "Wklej",
        "url_clear": "Wyczyść",
        "mode_label": "Tryb linku:",
        "mode_auto": "Auto (playlisty całe, Mix jako 1 utwór)",
        "mode_single": "Tylko 1 utwór (--no-playlist)",
        "mode_playlist": "Cała lista / Mix (--playlist)",
        "format_label": "Format:",
        "fmt_mp3": "Audio (MP3)",
        "fmt_aac": "Audio (AAC)",
        "fmt_opus": "Audio (OPUS)",
        "fmt_flac": "Audio (FLAC)",
        "fmt_wav": "Audio (WAV)",
        "fmt_m4a": "Audio (M4A)",
        "fmt_mp4": "Wideo (MP4)",
        "fmt_mkv": "Wideo (MKV)",
        "fmt_webm": "Wideo (WebM)",
        "opt_cover": "Osadź okładkę (ID3)",
        "opt_norm": "Normalizuj głośność (loudnorm)",
        "folder_label": "Folder docelowy",
        "folder_browse": "Przeglądaj…",
        "folder_open": "Otwórz folder",
        "btn_download": "Pobierz {fmt}",
        "btn_stop": "Stop",
        "btn_clear_logs": "Wyczyść logi",
        "theme_dark": "☀️ Jasny",
        "theme_light": "🌙 Ciemny",
        "status_placeholder": "Wklej link i kliknij „Pobierz”.",
        "status_analyzing": "Analizowanie adresu URL…",
        "status_downloading": "Pobieranie…",
        "log_header": "Dziennik zdarzeń",
        "log_success_download": "Pobieranie zakończone pomyślnie.",
        "log_error_download": "Pobieranie zakończone błędem (kod {rc}). Zobacz dziennik powyżej.",
        "dialog_warning_url": "Wklej URL YouTube, Spotify, Twitch, Kick lub dowolny serwis yt-dlp.",
        "dialog_warning_folder": "Wybierz folder docelowy.",
        "dialog_error_title": "Błąd",
        "dialog_error_cli": "Pobieranie zakończone błędem (kod {rc}). Zobacz dziennik zdarzeń.",
        "dialog_success_title": "Sukces",
        "dialog_success_msg": "Pobieranie zakończone pomyślnie.",
        "dialog_exit": "Pobieranie trwa. Zakończyć mimo to?",
        "msg_start": ">>> Start: {url}",
        "msg_folder": ">>> Folder: {out} | Tryb: {mode} | Format: {fmt} | Okładka: {cover} | Normalizacja: {norm}",
        "status_item": "Plik {idx} z {total}",
        "status_live": "NA ŻYWO • {downloaded} • {speed} • {file}",
        "badge_live": "NA ŻYWO",
        "badge_stopped": "Zatrzymano",
        "msg_stopped": "Pobieranie zatrzymane przez użytkownika.",
        "meta_artist": "Artysta",
        "meta_album": "Album",
        "meta_genre": "Gatunek",
        "meta_year": "Rok",
        "meta_comment": "Komentarz",
        "use_metadata": "Dodaj metadane",
        "proxy_label": "Proxy",
        "proxy_help": "Serwer proxy (np. http://127.0.0.1:8080)",
        "use_proxy": "Użyj proxy",
        "use_user_agent": "Użyj User-Agent",
        "user_agent_label": "User-Agent",
        "user_agent_help": "Niestandardowy User-Agent (puste = rotacja)",
        "skip_existing": "Pomiń istniejące pliki",
        "workers": "Wątki:",
        "workers_enable": "Użyj wątków dla playlisty",
        "cookies_browser": "Ciasteczka z przeglądarki:",
        "cookies_browser_enable": "Użyj ciasteczek z przeglądarki",
        "cookies_file": "Plik cookies.txt:",
        "cookies_browse": "Przeglądaj…",
        "retag": "Retaguj istniejący plik",
        "history_tab": "Historia",
        "history_empty": "Brak historii pobrań",
        "history_clear": "Wyczyść historię",
        "history_export": "Eksportuj CSV",
    },
}

SUPPORTED_LANGS = {
    "en": {"flag": "🇺🇸", "name": "English"},
    "es": {"flag": "🇪🇸", "name": "Español"},
    "pl": {"flag": "🇵🇱", "name": "Polski"},
}


def t(key, lang="en", **kwargs):
    """Returns a translated string for the key and language, with optional formatting."""
    text = TRANSLATIONS.get(lang, TRANSLATIONS["en"]).get(key, TRANSLATIONS["en"].get(key, key))
    if kwargs:
        try:
            return text.format(**kwargs)
        except (KeyError, IndexError):
            return text
    return text


def parse_progress_line(line):
    """Extracts progress data from a stdout line of yt2mp3.py or returns None."""
    match = PROGRESS_RE.match((line or "").strip())
    if not match:
        return None
    try:
        pct = max(0.0, min(100.0, float(match.group("pct"))))
    except ValueError:
        return None
    return {
        "pct": pct,
        "total": match.group("total"),
        "speed": match.group("speed"),
        "eta": match.group("eta"),
        "file": match.group("file"),
    }


def parse_item_line(line):
    """Extracts the current file index and total count from an `[item] x/y` line."""
    match = ITEM_RE.match((line or "").strip())
    if not match:
        return None
    return {
        "index": int(match.group("idx")),
        "total": int(match.group("total")),
        "name": (match.group("name") or "").strip(),
    }


def parse_live_progress_line(line):
    """Extracts LIVE progress data from a `[download] LIVE ...` line."""
    match = LIVE_PROGRESS_RE.match((line or "").strip())
    if not match:
        return None
    return {
        "downloaded": match.group("downloaded"),
        "speed": match.group("speed"),
        "file": match.group("file"),
    }


def build_cli_command(cli_script, url, out, playlist_mode="auto", python_exe=None, media_format="mp3", embed_thumbnail=True, normalize=False, metadata=None):
    """Builds the CLI argument list for yt2mp3.py based on the selected mode and format."""
    cmd = [python_exe or sys.executable, str(cli_script), url, "--out", out]
    if playlist_mode == "single":
        cmd.append("--no-playlist")
    elif playlist_mode == "playlist":
        cmd.append("--playlist")
    if media_format == "mp4":
        cmd.extend(["--format", "mp4"])
    if not embed_thumbnail:
        cmd.append("--no-thumbnail")
    if normalize:
        cmd.append("--normalize")
    if metadata:
        if metadata.get("artist"):
            cmd.extend(["--artist", metadata["artist"]])
        if metadata.get("album"):
            cmd.extend(["--album", metadata["album"]])
        if metadata.get("genre"):
            cmd.extend(["--genre", metadata["genre"]])
        if metadata.get("date"):
            cmd.extend(["--year", metadata["date"]])
        if metadata.get("comment"):
            cmd.extend(["--comment", metadata["comment"]])
    return cmd


def load_config(config_path=CONFIG_FILE):
    """Loads configuration from a JSON file; returns an empty dict on error."""
    try:
        if Path(config_path).exists():
            data = json.loads(Path(config_path).read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except (OSError, json.JSONDecodeError):
        pass
    return {}


def save_config(config_path, data):
    """Saves configuration to a JSON file (ignores write errors)."""
    try:
        Path(config_path).write_text(
            json.dumps(data, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except OSError:
        pass


def classify_log_tag(text):
    """Chooses a color tag for a log line."""
    stripped = (text or "").strip()
    if stripped.startswith(("BŁĄD", "WYJĄTEK", "ERROR:")):
        return "error"
    if stripped.startswith(("UWAGA:", "WARNING:")):
        return "warning"
    if stripped.startswith(("Gotowe:", ">>> Gotowe", "[download] Zakończono")):
        return "success"
    if stripped.startswith((">>>", "Analizuję", "Wykryto", "Spotify:")):
        return "info"
    return "normal"


class _GuiLogStream:
    """Text stream forwarding stdout/stderr lines live to the GUI."""

    def __init__(self, emit_line):
        self._emit_line = emit_line
        self._buffer = ""

    def write(self, text):
        if not text:
            return 0
        self._buffer += text.replace("\r\n", "\n").replace("\r", "\n")
        while "\n" in self._buffer:
            line, self._buffer = self._buffer.split("\n", 1)
            if line:
                self._emit_line(line)
        return len(text)

    def flush(self):
        if self._buffer:
            self._emit_line(self._buffer)
            self._buffer = ""


class Yt2Mp3Gui:
    """Modern YT2MP3 application window based on ttk (clam theme, dark mode)."""

    def __init__(self, root):
        self.root = root
        self.config = load_config(CONFIG_FILE)
        self.lang = self.config.get("lang", "en")
        self.root.title(t("app_title", self.lang))
        self.root.geometry("820x640")
        self.root.minsize(680, 520)
        self.root.configure(bg=PALETTE["bg"])

        self.worker_thread = None
        self.cancel_event = threading.Event()
        self.current_item = None
        self.total_items = None
        self.completed_items = set()
        # Ukryte uwagi techniczne (deno/EJS challenge solver itp.) — zwijane w logu
        self.hidden_technical_warnings = []
        self.technical_warnings_shown = False

        self._setup_styles()
        self._build_ui()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _setup_styles(self):
        style = ttk.Style(self.root)
        if "clam" in style.theme_names():
            style.theme_use("clam")

        self._apply_styles()

    def _apply_styles(self):
        style = ttk.Style(self.root)
        if "clam" in style.theme_names():
            style.theme_use("clam")

        ui_font = ("Segoe UI", 10) if sys.platform.startswith("win") else ("TkDefaultFont", 10)
        title_font = ("Segoe UI", 16, "bold") if sys.platform.startswith("win") else ("TkDefaultFont", 16, "bold")
        section_font = ("Segoe UI", 10, "bold") if sys.platform.startswith("win") else ("TkDefaultFont", 10, "bold")
        small_font = ("Segoe UI", 9) if sys.platform.startswith("win") else ("TkDefaultFont", 9)

        style.configure(".", background=PALETTE["bg"], foreground=PALETTE["fg"], font=ui_font)
        style.configure("App.TFrame", background=PALETTE["bg"])
        style.configure("Card.TFrame", background=PALETTE["card"], relief="flat")
        style.configure("CardInner.TFrame", background=PALETTE["card"])

        style.configure("Title.TLabel", background=PALETTE["bg"], foreground=PALETTE["fg"], font=title_font)
        style.configure("Subtitle.TLabel", background=PALETTE["bg"], foreground=PALETTE["muted"], font=small_font)
        style.configure("CardTitle.TLabel", background=PALETTE["card"], foreground=PALETTE["fg"], font=section_font)
        style.configure("Muted.TLabel", background=PALETTE["card"], foreground=PALETTE["muted"], font=small_font)
        style.configure("Status.TLabel", background=PALETTE["bg"], foreground=PALETTE["info"], font=small_font)
        style.configure("Badge.TLabel", background=PALETTE["card"], foreground=PALETTE["info"], font=section_font, padding=(10, 4))

        style.configure(
            "Modern.TEntry",
            fieldbackground=PALETTE["input_bg"],
            foreground=PALETTE["fg"],
            insertcolor=PALETTE["info"],
            bordercolor=PALETTE["border"],
            lightcolor=PALETTE["info"],
            darkcolor=PALETTE["border"],
            padding=(8, 6),
        )

        style.configure(
            "Modern.TCombobox",
            fieldbackground=PALETTE["input_bg"],
            background=PALETTE["input_bg"],
            foreground=PALETTE["fg"],
            arrowcolor=PALETTE["info"],
            bordercolor=PALETTE["border"],
            lightcolor=PALETTE["border"],
            darkcolor=PALETTE["border"],
            padding=(6, 4),
        )
        style.map(
            "Modern.TCombobox",
            fieldbackground=[("readonly", PALETTE["input_bg"]), ("focus", PALETTE["input_bg"])],
            foreground=[("readonly", PALETTE["fg"]), ("focus", PALETTE["fg"])],
            background=[("readonly", PALETTE["card"]), ("focus", PALETTE["card"])],
        )

        style.configure(
            "Modern.TRadiobutton",
            background=PALETTE["card"],
            foreground=PALETTE["fg"],
            indicatorcolor=PALETTE["input_bg"],
            font=small_font,
        )
        style.map(
            "Modern.TRadiobutton",
            background=[("active", PALETTE["card"])],
            indicatorcolor=[("selected", PALETTE["accent"])],
        )

        style.configure(
            "Modern.TCheckbutton",
            background=PALETTE["card"],
            foreground=PALETTE["fg"],
            font=small_font,
        )
        style.map(
            "Modern.TCheckbutton",
            background=[("active", PALETTE["card"])],
            foreground=[("disabled", PALETTE["muted"])],
        )

        style.configure(
            "Primary.TButton",
            background=PALETTE["accent"],
            foreground="#ffffff",
            borderwidth=0,
            focusthickness=0,
            padding=(16, 8),
            font=section_font,
        )
        style.map(
            "Primary.TButton",
            background=[("disabled", PALETTE["accent_disabled"]), ("active", PALETTE["accent_hover"])],
            foreground=[("disabled", PALETTE["muted"])],
        )

        style.configure(
            "Secondary.TButton",
            background=PALETTE["secondary"],
            foreground=PALETTE["fg"],
            borderwidth=0,
            focusthickness=0,
            padding=(12, 7),
        )
        style.map(
            "Secondary.TButton",
            background=[("disabled", PALETTE["input_bg"]), ("active", PALETTE["secondary_hover"])],
            foreground=[("disabled", PALETTE["muted"])],
        )

        style.configure(
            "Stop.TButton",
            background="#b91c1c",
            foreground="#ffffff",
            borderwidth=0,
            focusthickness=0,
            padding=(14, 8),
            font=section_font,
        )
        style.map(
            "Stop.TButton",
            background=[("disabled", PALETTE["input_bg"]), ("active", "#dc2626")],
            foreground=[("disabled", PALETTE["muted"])],
        )

        style.configure(
            "Modern.Horizontal.TProgressbar",
            troughcolor=PALETTE["input_bg"],
            background=PALETTE["accent"],
            bordercolor=PALETTE["border"],
            lightcolor=PALETTE["accent"],
            darkcolor=PALETTE["accent"],
            thickness=10,
        )

    def apply_theme(self, theme):
        global PALETTE
        if theme == "light":
            PALETTE.clear()
            PALETTE.update(LIGHT_PALETTE)
        else:
            PALETTE.clear()
            # Restore dark palette (from module definition — reading from LIGHT_PALETTE is impossible,
            # so hardcode it)
            PALETTE.update(
                {
                    "bg": "#0f172a",
                    "card": "#1e293b",
                    "border": "#334155",
                    "input_bg": "#0b1220",
                    "fg": "#f8fafc",
                    "muted": "#94a3b8",
                    "accent": "#e11d48",
                    "accent_hover": "#f43f5e",
                    "accent_disabled": "#475569",
                    "secondary": "#334155",
                    "secondary_hover": "#475569",
                    "info": "#38bdf8",
                    "success": "#4ade80",
                    "warning": "#fbbf24",
                    "error": "#f87171",
                }
            )
        self._apply_styles()
        self.root.configure(bg=PALETTE["bg"])
        self.log.configure(bg=PALETTE["input_bg"], fg=PALETTE["fg"], insertbackground=PALETTE["info"])
        self.theme_btn.configure(
            text="☀️ Jasny" if theme == "dark" else "🌙 Ciemny"
        )
        # Refresh log color tags
        self.log.tag_config("normal", foreground=PALETTE["fg"])
        self.log.tag_config("info", foreground=PALETTE["info"])
        self.log.tag_config("success", foreground=PALETTE["success"])
        self.log.tag_config("warning", foreground=PALETTE["warning"])
        self.log.tag_config("error", foreground=PALETTE["error"])
        self.log.tag_config("technical", foreground=PALETTE["muted"])

    def _toggle_theme(self):
        new_theme = "light" if self.theme_var.get() == "dark" else "dark"
        self.theme_var.set(new_theme)
        self.apply_theme(new_theme)
        self.config["theme"] = new_theme
        save_config(CONFIG_FILE, self.config)

    def _toggle_lang(self):
        langs = list(SUPPORTED_LANGS.keys())
        current = self.lang
        next_idx = (langs.index(current) + 1) % len(langs)
        self.lang = langs[next_idx]
        self.theme_btn.configure(text=t("theme_dark", self.lang) if self.theme_var.get() == "dark" else t("theme_light", self.lang))
        self.lang_btn.configure(text=f"{SUPPORTED_LANGS[self.lang]['flag']} {SUPPORTED_LANGS[self.lang]['name']}")
        self.root.title(t("app_title", self.lang))
        self.config["lang"] = self.lang
        save_config(CONFIG_FILE, self.config)
        self._rebuild_ui()

    def _rebuild_ui(self):
        self.container.destroy()
        self._build_ui()

    def _make_card(self, parent):
        outer = tk.Frame(parent, bg=PALETTE["border"], padx=1, pady=1)
        inner = ttk.Frame(outer, style="Card.TFrame", padding=(14, 12))
        inner.pack(fill="both", expand=True)
        return outer, inner

    def _build_ui(self):
        if hasattr(self, "container") and self.container is not None:
            self.container.destroy()
        container = ttk.Frame(self.root, style="App.TFrame", padding=(18, 16))
        container.pack(fill="both", expand=True)
        self.container = container

        # Header
        header = ttk.Frame(container, style="App.TFrame")
        header.pack(fill="x", pady=(0, 12))
        header_left = ttk.Frame(header, style="App.TFrame")
        header_left.pack(side="left", fill="x", expand=True)
        ttk.Label(header_left, text="YT2MP3", style="Title.TLabel").pack(anchor="w")
        ttk.Label(
            header_left,
            text=t("app_subtitle", self.lang),
            style="Subtitle.TLabel",
        ).pack(anchor="w", pady=(2, 0))

        self.badge_var = tk.StringVar(value=t("badge_ready", self.lang))
        self.badge_label = ttk.Label(header, textvariable=self.badge_var, style="Badge.TLabel")
        self.badge_label.pack(side="right", anchor="n")

        # Język z flagą — u góry, obok trybu ciemnego/jasnego
        self.lang_btn = ttk.Button(
            header,
            text=f"{SUPPORTED_LANGS[self.lang]['flag']} {SUPPORTED_LANGS[self.lang]['name']}",
            style="Secondary.TButton",
            command=self._toggle_lang,
        )
        self.lang_btn.pack(side="right", anchor="n", padx=(0, 8))

        # Card 1: Source and mode
        url_card, url_inner = self._make_card(container)
        url_card.pack(fill="x", pady=(0, 10))

        ttk.Label(url_inner, text=t("url_label", self.lang), style="CardTitle.TLabel").pack(anchor="w")
        url_row = ttk.Frame(url_inner, style="CardInner.TFrame")
        url_row.pack(fill="x", pady=(8, 8))

        self.url_var = tk.StringVar()
        self.url_entry = ttk.Entry(url_row, textvariable=self.url_var, style="Modern.TEntry")
        self.url_entry.pack(side="left", fill="x", expand=True)
        self.url_entry.bind("<Return>", lambda _e: self._start_download())
        ttk.Button(url_row, text="📋 " + t("url_paste", self.lang), style="Secondary.TButton", command=self._paste).pack(
            side="left", padx=(8, 0)
        )
        ttk.Button(url_row, text="🗑️ " + t("url_clear", self.lang), style="Secondary.TButton", command=lambda: self.url_var.set("")).pack(
            side="left", padx=(6, 0)
        )

        mode_row = ttk.Frame(url_inner, style="CardInner.TFrame")
        mode_row.pack(fill="x")
        ttk.Label(mode_row, text=t("mode_label", self.lang), style="Muted.TLabel").pack(side="left", padx=(0, 10))
        self.playlist_mode_var = tk.StringVar(value=self.config.get("playlist_mode", "auto"))
        self.playlist_mode_var.trace_add("write", self._toggle_workers_checkbox)
        for value, key in (
            ("auto", "mode_auto"),
            ("single", "mode_single"),
            ("playlist", "mode_playlist"),
        ):
            ttk.Radiobutton(
                mode_row,
                text=t(key, self.lang),
                value=value,
                variable=self.playlist_mode_var,
                style="Modern.TRadiobutton",
            ).pack(side="left", padx=(0, 12))

        format_row = ttk.Frame(url_inner, style="CardInner.TFrame")
        format_row.pack(fill="x", pady=(6, 0))
        ttk.Label(format_row, text=t("format_label", self.lang), style="Muted.TLabel").pack(side="left", padx=(0, 10))
        self.format_var = tk.StringVar(value=self.config.get("media_format", "mp3"))
        # All supported audio and video formats.
        self.format_choices = [
            ("mp3", "fmt_mp3"),
            ("aac", "fmt_aac"),
            ("opus", "fmt_opus"),
            ("flac", "fmt_flac"),
            ("wav", "fmt_wav"),
            ("m4a", "fmt_m4a"),
            ("mp4", "fmt_mp4"),
            ("mkv", "fmt_mkv"),
            ("webm", "fmt_webm"),
        ]
        # Label -> internal value mapping (e.g. "Audio (MP3)" -> "mp3").
        self._format_map = {t(key, self.lang): value for value, key in self.format_choices}
        self.format_combo = ttk.Combobox(
            format_row,
            textvariable=self.format_var,
            values=[t(key, self.lang) for _, key in self.format_choices],
            width=22,
            state="readonly",
            style="Modern.TCombobox",
        )
        self.format_combo.pack(side="left")
        # Bind format change to download button label update.
        self.format_combo.bind("<<ComboboxSelected>>", lambda _e: self._update_download_button_label())
        # Set initial correct label (combobox holds label, format_var holds internal value).
        self._sync_format_var()

        # Additional options (for audio)
        options_row = ttk.Frame(url_inner, style="CardInner.TFrame")
        options_row.pack(fill="x", pady=(6, 0))
        self.embed_thumbnail_var = tk.BooleanVar(value=self.config.get("embed_thumbnail", True))
        self.normalize_var = tk.BooleanVar(value=self.config.get("normalize", False))
        self.skip_existing_var = tk.BooleanVar(value=self.config.get("skip_existing", False))
        ttk.Checkbutton(
            options_row,
            text=t("opt_cover", self.lang),
            variable=self.embed_thumbnail_var,
            style="Modern.TCheckbutton",
        ).pack(side="left", padx=(0, 16))
        ttk.Checkbutton(
            options_row,
            text=t("opt_norm", self.lang),
            variable=self.normalize_var,
            style="Modern.TCheckbutton",
        ).pack(side="left")
        ttk.Checkbutton(
            options_row,
            text=t("skip_existing", self.lang),
            variable=self.skip_existing_var,
            style="Modern.TCheckbutton",
        ).pack(side="left", padx=(16, 0))
        self.workers_enabled_var = tk.BooleanVar(value=self.config.get("workers_enabled", False))
        self.workers_checkbox = ttk.Checkbutton(
            options_row,
            text=t("workers_enable", self.lang),
            variable=self.workers_enabled_var,
            command=self._toggle_workers_spinbox,
            style="Modern.TCheckbutton",
        )
        self.workers_checkbox.pack(side="left", padx=(16, 4))
        self.workers_var = tk.IntVar(value=self.config.get("workers", 4))
        self.workers_spinbox = ttk.Spinbox(
            options_row,
            from_=1,
            to=16,
            textvariable=self.workers_var,
            width=4,
            style="Modern.TEntry",
        )
        self.workers_spinbox.pack(side="left")
        self._toggle_workers_spinbox()

        # Proxy and user-agent fields
        proxy_row = ttk.Frame(url_inner, style="CardInner.TFrame")
        proxy_row.pack(fill="x", pady=(6, 0))
        # Proxy toggle checkbox (not enabled by default)
        self.proxy_enabled_var = tk.BooleanVar(value=bool(self.config.get("proxy", "")))
        ttk.Checkbutton(
            proxy_row,
            text=t("use_proxy", self.lang),
            variable=self.proxy_enabled_var,
            command=self._toggle_proxy,
            style="Modern.TCheckbutton",
        ).pack(side="left", padx=(0, 4))
        ttk.Label(proxy_row, text=t("proxy_label", self.lang) + ":", style="Muted.TLabel").pack(side="left", padx=(0, 4))
        self.proxy_var = tk.StringVar(value=self.config.get("proxy", ""))
        # Combobox with popular proxies + option to enter custom one
        self.proxy_combo = ttk.Combobox(
            proxy_row,
            textvariable=self.proxy_var,
            values=[
                "",
                "http://127.0.0.1:8888",
                "http://127.0.0.1:3128",
                "http://127.0.0.1:8080",
                "http://127.0.0.1:8180",
            ],
            width=25,
            style="Modern.TCombobox",
        )
        self.proxy_combo.pack(side="left", padx=(0, 10))
        self._toggle_proxy()
        self.user_agent_enabled_var = tk.BooleanVar(value=bool(self.config.get("user_agent", "")))
        ttk.Checkbutton(
            proxy_row,
            text=t("use_user_agent", self.lang),
            variable=self.user_agent_enabled_var,
            command=self._toggle_user_agent,
            style="Modern.TCheckbutton",
        ).pack(side="left", padx=(10, 4))
        ttk.Label(proxy_row, text=t("user_agent_label", self.lang) + ":", style="Muted.TLabel").pack(side="left", padx=(4, 4))
        # Combobox with described User-Agents; stored value is the description, backend resolves to UA string.
        self.user_agent_var = tk.StringVar(value=self.config.get("user_agent", "") if self.user_agent_enabled_var.get() else "")
        ua_labels = [desc for desc, _ua in USER_AGENTS_DESCRIBED]
        self.user_agent_combo = ttk.Combobox(
            proxy_row,
            textvariable=self.user_agent_var,
            values=ua_labels,
            width=25,
            state="readonly" if self.user_agent_enabled_var.get() else "disabled",
            style="Modern.TCombobox",
        )
        self.user_agent_combo.pack(side="left")
        # If the stored value doesn't match any description (e.g. older config with raw UA),
        # show it as a custom option.
        if self.user_agent_var.get() not in ua_labels:
            self.user_agent_combo.set(self.user_agent_var.get())

        # Cookies from browser (helps with Reddit etc. that require authentication)
        cookies_row = ttk.Frame(url_inner, style="CardInner.TFrame")
        cookies_row.pack(fill="x", pady=(6, 0))
        self.cookies_enabled_var = tk.BooleanVar(value=self.config.get("cookies_enabled", False))
        self.cookies_checkbox = ttk.Checkbutton(
            cookies_row,
            text=t("cookies_browser_enable", self.lang),
            variable=self.cookies_enabled_var,
            command=self._toggle_cookies_combo,
            style="Modern.TCheckbutton",
        )
        self.cookies_checkbox.pack(side="left", padx=(0, 4))
        ttk.Label(cookies_row, text=t("cookies_browser", self.lang), style="Muted.TLabel").pack(
            side="left", padx=(4, 4)
        )
        self.cookies_browser_var = tk.StringVar(value=self.config.get("cookies_browser", "chrome"))
        self.cookies_combo = ttk.Combobox(
            cookies_row,
            textvariable=self.cookies_browser_var,
            values=["chrome", "firefox", "edge", "safari", "opera", "brave", "vivaldi"],
            width=12,
            state="readonly" if self.cookies_enabled_var.get() else "disabled",
            style="Modern.TCombobox",
        )
        self.cookies_combo.pack(side="left")
        ttk.Label(cookies_row, text=t("cookies_file", self.lang), style="Muted.TLabel").pack(
            side="left", padx=(10, 4)
        )
        self.cookies_file_var = tk.StringVar(value=self.config.get("cookies_file", ""))
        self.cookies_file_entry = ttk.Entry(
            cookies_row,
            textvariable=self.cookies_file_var,
            width=30,
            style="Modern.TEntry",
            state="normal" if self.cookies_enabled_var.get() else "disabled",
        )
        self.cookies_file_entry.pack(side="left", padx=(0, 4))
        self.cookies_browse_btn = ttk.Button(
            cookies_row,
            text=t("cookies_browse", self.lang),
            command=self._browse_cookies_file,
            state="normal" if self.cookies_enabled_var.get() else "disabled",
        )
        self.cookies_browse_btn.pack(side="left")

        # Metadata fields (behind checkbox)
        self.meta_enabled_var = tk.BooleanVar(
            value=any(self.config.get(f"meta_{key}", "") for key in ("artist", "album", "genre", "year", "comment"))
        )
        meta_toggle_row = ttk.Frame(url_inner, style="CardInner.TFrame")
        meta_toggle_row.pack(fill="x", pady=(6, 0))
        ttk.Checkbutton(
            meta_toggle_row,
            text=t("use_metadata", self.lang),
            variable=self.meta_enabled_var,
            command=self._toggle_metadata,
            style="Modern.TCheckbutton",
        ).pack(side="left")
        self.meta_frame = ttk.Frame(url_inner, style="CardInner.TFrame")
        self.meta_vars = {}
        for key, label_key, placeholder in (
            ("artist", "meta_artist", "Artysta"),
            ("album", "meta_album", "Album"),
            ("genre", "meta_genre", "Gatunek"),
            ("year", "meta_year", "Rok"),
            ("comment", "meta_comment", "Komentarz"),
        ):
            var = tk.StringVar(value=self.config.get(f"meta_{key}", ""))
            self.meta_vars[key] = var
            lbl = ttk.Label(self.meta_frame, text=t(label_key, self.lang) + ":", style="Muted.TLabel")
            lbl.pack(side="left", padx=(0, 4))
            ent = ttk.Entry(self.meta_frame, textvariable=var, style="Modern.TEntry", width=18)
            ent.pack(side="left", padx=(0, 10))
        if self.meta_enabled_var.get():
            self.meta_frame.pack(fill="x", pady=(6, 0))

        sep = tk.Frame(container, height=1, bg=PALETTE["border"])
        sep.pack(fill="x", pady=10)

        # Card 2: Destination folder
        folder_card, folder_inner = self._make_card(container)
        folder_card.pack(fill="x", pady=(0, 12))

        ttk.Label(folder_inner, text=t("folder_label", self.lang), style="CardTitle.TLabel").pack(anchor="w")
        folder_row = ttk.Frame(folder_inner, style="CardInner.TFrame")
        folder_row.pack(fill="x", pady=(8, 0))

        default_dir = self.config.get("output_folder", str(Path.home() / "mp3"))
        self.folder_var = tk.StringVar(value=default_dir)
        self.folder_entry = ttk.Entry(folder_row, textvariable=self.folder_var, style="Modern.TEntry")
        self.folder_entry.pack(side="left", fill="x", expand=True)
        ttk.Button(folder_row, text="📁 " + t("folder_browse", self.lang), style="Secondary.TButton", command=self._browse).pack(
            side="left", padx=(8, 0)
        )
        ttk.Button(folder_row, text="📂 " + t("folder_open", self.lang), style="Secondary.TButton", command=self._open_folder).pack(
            side="left", padx=(6, 0)
        )

        # Action buttons and progress bar
        action_row = ttk.Frame(container, style="App.TFrame")
        action_row.pack(fill="x", pady=(0, 8))

        self.download_btn = ttk.Button(
            action_row, text="⬇️ " + t("btn_download", self.lang, fmt="MP3"), style="Primary.TButton", command=self._start_download
        )
        self.download_btn.pack(side="left")
        self._update_download_button_label()

        self.cancel_btn = ttk.Button(
            action_row, text="⏹️ " + t("btn_stop", self.lang), style="Stop.TButton", command=self._cancel, state="disabled"
        )
        self.cancel_btn.pack(side="left", padx=(8, 0))

        # Theme toggle (dark / light)
        self.theme_var = tk.StringVar(value=self.config.get("theme", "dark"))
        self.theme_btn = ttk.Button(
            action_row,
            text=t("theme_dark", self.lang) if self.theme_var.get() == "dark" else t("theme_light", self.lang),
            style="Secondary.TButton",
            command=self._toggle_theme,
        )
        self.theme_btn.pack(side="right", padx=(0, 6))

        # Język jest obsługiwany przez przycisk w nagłówku (patrz powyżej)

        ttk.Button(action_row, text=t("btn_clear_logs", self.lang), style="Secondary.TButton", command=self._clear_log).pack(
            side="right", padx=(0, 8)
        )
        ttk.Button(action_row, text="🏷️ Retaguj plik", style="Secondary.TButton", command=self._retag_file).pack(
            side="right", padx=(0, 8)
        )
        ttk.Button(action_row, text="⚠️ Uwagi techniczne", style="Secondary.TButton", command=self._toggle_technical_warnings).pack(
            side="right", padx=(0, 8)
        )

        self.status_var = tk.StringVar(value=t("status_placeholder", self.lang))
        ttk.Label(container, textvariable=self.status_var, style="Status.TLabel").pack(anchor="w", pady=(0, 4))

        self.progress = ttk.Progressbar(
            container, mode="determinate", maximum=100.0, value=0.0, style="Modern.Horizontal.TProgressbar"
        )
        self.progress.pack(fill="x", pady=(0, 4))
        self.progress_label = ttk.Label(container, text="0%", style="Muted.TLabel")
        self.progress_label.pack(anchor="e")

        sep = tk.Frame(container, height=1, bg=PALETTE["border"])
        sep.pack(fill="x", pady=10)

        # Logs
        log_card, log_inner = self._make_card(container)
        log_card.pack(fill="both", expand=True)

        ttk.Label(log_inner, text=t("log_header", self.lang), style="CardTitle.TLabel").pack(anchor="w", pady=(0, 6))
        log_frame = ttk.Frame(log_inner, style="CardInner.TFrame")
        log_frame.pack(fill="both", expand=True)

        mono_font = ("Consolas", 9) if sys.platform.startswith("win") else ("TkFixedFont", 9)
        self.log = tk.Text(
            log_frame,
            height=12,
            wrap="word",
            state="disabled",
            bg=PALETTE["input_bg"],
            fg=PALETTE["fg"],
            insertbackground=PALETTE["info"],
            relief="flat",
            padx=10,
            pady=8,
            font=mono_font,
        )
        self.log.pack(side="left", fill="both", expand=True)

        scroll = ttk.Scrollbar(log_frame, command=self.log.yview)
        scroll.pack(side="right", fill="y")
        self.log.configure(yscrollcommand=scroll.set)

        self.log.tag_config("normal", foreground=PALETTE["fg"])
        self.log.tag_config("info", foreground=PALETTE["info"])
        self.log.tag_config("success", foreground=PALETTE["success"])
        self.log.tag_config("warning", foreground=PALETTE["warning"])
        self.log.tag_config("error", foreground=PALETTE["error"])
        self.log.tag_config("technical", foreground=PALETTE["muted"])

        # Download history tab
        hist_card, hist_inner = self._make_card(container)
        hist_card.pack(fill="x", pady=(0, 12))

        ttk.Label(hist_inner, text=t("history_tab", self.lang), style="CardTitle.TLabel").pack(anchor="w")
        hist_row = ttk.Frame(hist_inner, style="CardInner.TFrame")
        hist_row.pack(fill="both", expand=True, pady=(6, 0))

        hist_frame = ttk.Frame(hist_row, style="CardInner.TFrame")
        hist_frame.pack(side="left", fill="both", expand=True)

        mono_font = ("Consolas", 9) if sys.platform.startswith("win") else ("TkFixedFont", 9)
        self.hist_log = tk.Text(
            hist_frame,
            height=6,
            wrap="word",
            state="disabled",
            bg=PALETTE["input_bg"],
            fg=PALETTE["fg"],
            insertbackground=PALETTE["info"],
            relief="flat",
            padx=8,
            pady=6,
            font=mono_font,
        )
        self.hist_log.pack(side="left", fill="both", expand=True)

        hist_scroll = ttk.Scrollbar(hist_frame, command=self.hist_log.yview)
        hist_scroll.pack(side="right", fill="y")
        self.hist_log.configure(yscrollcommand=hist_scroll.set)

        hist_btn_row = ttk.Frame(hist_row, style="CardInner.TFrame")
        hist_btn_row.pack(side="right", fill="y", padx=(8, 0))

        ttk.Button(hist_btn_row, text="🗑️ " + t("history_clear", self.lang), style="Secondary.TButton", command=self._clear_history).pack(fill="x", pady=(0, 4))
        ttk.Button(hist_btn_row, text="📤 " + t("history_export", self.lang), style="Secondary.TButton", command=self._export_history).pack(fill="x")

        self._refresh_history()

    def _update_download_button_label(self):
        fmt = (self._get_format_value() or "mp3").upper()
        self.download_btn.configure(text="⬇️ " + t("btn_download", self.lang, fmt=fmt))

    def _get_format_value(self):
        """Returns the internal format value (e.g. 'mp3') for the current combobox label."""
        label = self.format_var.get() or ""
        return self._format_map.get(label, label)

    def _sync_format_var(self):
        """Sets the combobox to the label corresponding to the format value from config."""
        internal = self.config.get("media_format", "mp3")
        for value, key in self.format_choices:
            if value == internal:
                self.format_var.set(t(key, self.lang))
                return
        # Fallback: if config value unknown, use the first one.
        if self.format_choices:
            self.format_var.set(t(self.format_choices[0][1], self.lang))

    def _set_badge(self, text, color):
        self.badge_var.set(text)
        self.badge_label.configure(foreground=color)

    def _paste(self):
        try:
            self.url_var.set(self.root.clipboard_get().strip())
        except tk.TclError:
            pass

    def _browse(self):
        initial = self.folder_var.get() or str(Path.home())
        d = filedialog.askdirectory(title="Wybierz folder docelowy", initialdir=initial)
        if d:
            self.folder_var.set(d)

    def _open_folder(self):
        folder = Path(self.folder_var.get().strip() or str(Path.home()))
        if not folder.exists():
            messagebox.showinfo("Informacja", f"Folder jeszcze nie istnieje:\n{folder}")
            return
        try:
            if sys.platform.startswith("win"):
                os.startfile(str(folder))
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(folder)])
            else:
                subprocess.Popen(["xdg-open", str(folder)])
        except OSError as e:
            messagebox.showerror("Błąd", f"Nie można otworzyć folderu: {e}")

    def _log(self, text, tag="normal"):
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n", tag)
        self.log.see("end")
        self.log.configure(state="disabled")

    def _clear_log(self):
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")
        # Przy czyszczeniu logu kasujemy też ukryte uwagi techniczne
        self.hidden_technical_warnings = []
        self.technical_warnings_shown = False

    def _toggle_technical_warnings(self):
        """Rozwija/zwija ukryte uwagi techniczne (deno/EJS challenge solver) w logu."""
        if not self.hidden_technical_warnings:
            self._log("Brak ukrytych uwag technicznych.")
            return
        if self.technical_warnings_shown:
            # Zwijamy: usuwamy rozwinięte linie, zostawiamy jedną zwięzłą
            self.log.configure(state="normal")
            # Znajdź i usuń wszystkie linie z tagiem "technical_detail"
            # (proste podejście: wyczyść i odbuduj log z zachowaniem nie-technicznych linii)
            content = self.log.get("1.0", "end").splitlines()
            self.log.delete("1.0", "end")
            for line in content:
                if line.strip() and not line.startswith("    • "):
                    self.log.insert("end", line + "\n")
            self.log.configure(state="disabled")
            self.technical_warnings_shown = False
            self._log(f"⚠️ Ukryte uwagi techniczne ({len(self.hidden_technical_warnings)}) — kliknij, aby rozwinąć", tag="technical")
        else:
            # Rozwijamy: wstawiamy szczegóły po ostatniej linii
            self.log.configure(state="normal")
            self.log.insert("end", "\n--- Szczegóły uwag technicznych ---\n", "technical")
            for i, w in enumerate(self.hidden_technical_warnings, 1):
                self.log.insert("end", f"    • {i}. {w}\n", "technical")
            self.log.insert("end", "--- Koniec szczegółów ---\n", "technical")
            self.log.see("end")
            self.log.configure(state="disabled")
            self.technical_warnings_shown = True

    def _refresh_history(self):
        self.hist_log.configure(state="normal")
        self.hist_log.delete("1.0", "end")
        try:
            history = yt2mp3.load_history()
        except Exception as e:  # noqa: BLE001
            self.hist_log.insert("end", f"Błąd odczytu historii: {e}\n")
            self.hist_log.configure(state="disabled")
            return
        if not history:
            self.hist_log.insert("end", t("history_empty", self.lang) + "\n")
        else:
            for rec in reversed(history[-50:]):
                ts = rec.get("timestamp", "")
                status = rec.get("status", "")
                title = rec.get("title", "")
                artist = rec.get("artist", "")
                url = rec.get("url", "")
                line = f"[{ts}] [{status}] {artist} - {title} | {url}\n"
                self.hist_log.insert("end", line)
        self.hist_log.see("end")
        self.hist_log.configure(state="disabled")

    def _clear_history(self):
        try:
            yt2mp3.HISTORY_FILE.write_text("[]", encoding="utf-8") if yt2mp3.HISTORY_FILE.exists() else None
        except Exception as e:  # noqa: BLE001
            self._log(f"Błąd czyszczenia historii: {e}")
        self._refresh_history()

    def _export_history(self):
        from tkinter import filedialog
        history = yt2mp3.load_history()
        if not history:
            messagebox.showinfo(t("history_empty", self.lang), t("history_empty", self.lang))
            return
        path = filedialog.asksaveasfilename(
            defaultextension=".csv",
            filetypes=[("CSV", "*.csv")],
            title=t("history_export", self.lang),
        )
        if not path:
            return
        import csv
        with open(path, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["timestamp", "status", "artist", "title", "url", "format", "error"])
            for rec in history:
                w.writerow([
                    rec.get("timestamp", ""),
                    rec.get("status", ""),
                    rec.get("artist", ""),
                    rec.get("title", ""),
                    rec.get("url", ""),
                    rec.get("format", ""),
                    rec.get("error", ""),
                ])
        messagebox.showinfo("Eksport", f"Historia wyeksportowana do:\n{path}")

    def _handle_output_line(self, line):
        item = parse_item_line(line)
        if item:
            idx = item["index"]
            total = item["total"]
            self.total_items = total
            self.completed_items.add(idx)
            # Postęp tylko w przód: liczba unikalnych elementów, które começaram się pobierać
            done = len(self.completed_items)
            pct = (done / max(1, total)) * 100.0
            self.current_item = idx
            self._set_badge(t("status_item", self.lang, idx=done, total=total), PALETTE["info"])
            if item["name"]:
                self.progress.stop()
                self.progress.configure(mode="determinate", maximum=100.0)
                self.progress["value"] = pct
                self.status_var.set(
                    t("status_item", self.lang, idx=done, total=total)
                    + f" • Cięcie ffmpeg • {item['name']}"
                )
            else:
                self.progress["value"] = pct
                self.status_var.set(
                    t("status_item", self.lang, idx=done, total=total) + "…"
                )
                self._log(t("status_item", self.lang, idx=done, total=total))
            return

        live = parse_live_progress_line(line)
        if live:
            if str(self.progress.cget("mode")) != "indeterminate":
                self.progress.configure(mode="indeterminate")
                self.progress.start(12)
            self._set_badge(t("badge_live", self.lang), PALETTE["accent"])
            done = len(self.completed_items) if self.total_items else 0
            prefix = (
                t("status_item", self.lang, idx=done, total=self.total_items) + " • "
                if self.current_item and self.total_items
                else ""
            )
            self.status_var.set(
                f"{prefix}{t('status_live', self.lang, downloaded=live['downloaded'], speed=live['speed'], file=live['file'])}"
            )
            return

        parsed = parse_progress_line(line)
        if parsed:
            if str(self.progress.cget("mode")) != "determinate":
                self.progress.stop()
                self.progress.configure(mode="determinate", maximum=100.0)
            self.progress["value"] = parsed["pct"]
            self.progress_label.configure(text=f"{parsed['pct']:.0f}%")
            done = len(self.completed_items) if self.total_items else 0
            prefix = (
                t("status_item", self.lang, idx=done, total=self.total_items) + " • "
                if self.current_item and self.total_items
                else ""
            )
            self.status_var.set(
                f"{prefix}{parsed['pct']:.1f}% • {parsed['speed']} • ETA {parsed['eta']} • {parsed['file']}"
            )
            return

        # Ukryte uwagi techniczne (deno / EJS challenge solver) — nie zaśmiecają logu,
        # trafiają do zwijanej listy którą można rozwinąć przyciskiem obok logów.
        if line.startswith("UWAGA:") and any(
            k in line for k in ("Remote component challenge solver", "challenge solving failed", "EJS")
        ):
            self.hidden_technical_warnings.append(line)
            if not self.technical_warnings_shown:
                self._set_badge(t("badge_ready", self.lang), PALETTE["warning"])
                self._log(f"⚠️ Ukryte uwagi techniczne ({len(self.hidden_technical_warnings)}) — kliknij, aby rozwinąć", tag="technical")
            return

        # Only lines that don't match any progress/item/live pattern go to the log.
        # This avoids cluttering the log with progress lines and repeated yt-dlp warnings.
        if line.startswith("Analizuję URL:"):
            self.status_var.set(t("status_analyzing", self.lang))
        elif line.startswith(("Wykryto playlistę:", "Wykryto utwór Spotify:", "Spotify:")):
            self.status_var.set(line)
        elif line.startswith("[download] Zakończono"):
            if self.total_items and self.completed_items:
                # W trybie playlisty pasek jest sterowany liniami [item] N/M,
                # nie przeskakuj do 100% przy pierwszym zakończonym pliku.
                done = len(self.completed_items)
                pct = (done / max(1, self.total_items)) * 100.0
                self.progress["value"] = pct
                prefix = (
                    t("status_item", self.lang, idx=done, total=self.total_items) + " • "
                    if self.total_items
                    else ""
                )
                self.status_var.set(f"{prefix}Konwersja do MP3 (ffmpeg)…")
            else:
                self.progress["value"] = 100.0
                self.status_var.set("Konwersja do MP3 (ffmpeg)…")
        elif "@url:" in line and ("DuckDuckGo" in line or "Context Warnings" in line):
            # DuckDuckGo / kontekstowe ostrzeżenia — nie błędy, nie zaśmiecają logu.
            return
        else:
            self._log(line)

    def _toggle_proxy(self):
        """Toggles the proxy field on/off based on the checkbox."""
        state = "readonly" if self.proxy_enabled_var.get() else "disabled"
        self.proxy_combo.configure(state=state)
        if not self.proxy_enabled_var.get():
            self.proxy_var.set("")

    def _toggle_user_agent(self):
        """Toggles the user-agent field on/off based on the checkbox."""
        state = "readonly" if self.user_agent_enabled_var.get() else "disabled"
        self.user_agent_combo.configure(state=state)
        if not self.user_agent_enabled_var.get():
            self.user_agent_var.set("")

    def _toggle_cookies_combo(self):
        """Toggles the cookies browser combobox on/off based on the checkbox."""
        state = "readonly" if self.cookies_enabled_var.get() else "disabled"
        self.cookies_combo.configure(state=state)
        entry_state = "normal" if self.cookies_enabled_var.get() else "disabled"
        self.cookies_file_entry.configure(state=entry_state)
        self.cookies_browse_btn.configure(state=entry_state)

    def _browse_cookies_file(self):
        from tkinter import filedialog
        path = filedialog.askopenfilename(
            title="Wybierz plik cookies.txt",
            filetypes=[("Cookies text file", "*.txt"), ("All files", "*.*")],
        )
        if path:
            self.cookies_file_var.set(path)

    def _toggle_metadata(self):
        """Shows/hides the metadata fields based on the checkbox."""
        if self.meta_enabled_var.get():
            self.meta_frame.pack(fill="x", pady=(6, 0))
        else:
            self.meta_frame.pack_forget()

    def _toggle_workers_checkbox(self, *args):
        """Enables the workers checkbox only when playlist mode is selected."""
        mode = self.playlist_mode_var.get()
        if mode == "playlist":
            self.workers_checkbox.configure(state="normal")
        else:
            self.workers_checkbox.configure(state="disabled")
            self.workers_enabled_var.set(False)
        self._toggle_workers_spinbox()

    def _toggle_workers_spinbox(self):
        """Enables the workers spinbox only when the checkbox is checked."""
        if self.workers_enabled_var.get():
            self.workers_spinbox.configure(state="normal")
        else:
            self.workers_spinbox.configure(state="disabled")

    def _start_download(self):
        if self.worker_thread is not None and self.worker_thread.is_alive():
            return
        url = self.url_var.get().strip()
        if not url:
            messagebox.showwarning(t("dialog_warning_url", self.lang), t("dialog_warning_url", self.lang))
            return
        out = self.folder_var.get().strip()
        if not out:
            messagebox.showwarning(t("dialog_warning_folder", self.lang), t("dialog_warning_folder", self.lang))
            return

        self._clear_log()

        mode = self.playlist_mode_var.get()
        fmt = self._get_format_value()
        embed_thumb = self.embed_thumbnail_var.get()
        normalize = self.normalize_var.get()
        skip_existing = self.skip_existing_var.get()
        if self.meta_enabled_var.get():
            metadata = {key: var.get().strip() for key, var in self.meta_vars.items()}
            metadata = {k: v for k, v in metadata.items() if v}  # remove empty
        else:
            metadata = None
        self.cancel_event.clear()
        self.current_item = None
        self.total_items = None
        self.completed_items = set()
        self.download_btn.configure(state="disabled")
        self.cancel_btn.configure(state="normal")
        self._set_badge(t("status_downloading", self.lang), PALETTE["info"])
        self.status_var.set("Uruchamianie…")
        self.progress.configure(mode="indeterminate", value=0.0)
        self.progress.start(12)

        save_config(
            CONFIG_FILE,
            {
                "output_folder": out,
                "playlist_mode": mode,
                "media_format": fmt,
                "embed_thumbnail": embed_thumb,
                "normalize": normalize,
                "skip_existing": skip_existing,
                "workers": self.workers_var.get(),
                "workers_enabled": self.workers_enabled_var.get(),
                "cookies_enabled": self.cookies_enabled_var.get(),
                "cookies_browser": self.cookies_browser_var.get(),
                "cookies_file": self.cookies_file_var.get(),
                "theme": self.theme_var.get(),
                "lang": self.lang,
                "proxy": self.proxy_var.get(),
                "proxy_enabled": self.proxy_enabled_var.get(),
                "user_agent": self.user_agent_var.get(),
                "user_agent_enabled": self.user_agent_enabled_var.get(),
                "meta_enabled": self.meta_enabled_var.get(),
                "meta_artist": self.meta_vars["artist"].get(),
                "meta_album": self.meta_vars["album"].get(),
                "meta_genre": self.meta_vars["genre"].get(),
                "meta_year": self.meta_vars["year"].get(),
                "meta_comment": self.meta_vars["comment"].get(),
            },
        )
        self._log(t("msg_start", self.lang, url=url))
        self._log(
            t(
                "msg_folder",
                self.lang,
                out=out,
                mode=mode,
                fmt=fmt.upper(),
                cover="tak" if embed_thumb else "nie",
                norm="tak" if normalize else "nie",
            )
        )

        self.worker_thread = threading.Thread(
            target=self._run_backend,
            kwargs={
                "url": url,
                "out": out,
                "mode": mode,
                "fmt": fmt,
                "embed_thumbnail": embed_thumb,
                "normalize": normalize,
                "metadata": metadata,
                "skip_existing": skip_existing,
                "max_workers": self.workers_var.get() if self.workers_enabled_var.get() else 1,
                "cookies_from_browser": self.cookies_browser_var.get() if self.cookies_enabled_var.get() else None,
                "cookiefile": self.cookies_file_var.get() if self.cookies_enabled_var.get() else None,
            },
            daemon=True,
        )
        self.worker_thread.start()

    def _run_backend(
        self, url, out, mode, fmt, embed_thumbnail=False, normalize=False, metadata=None, skip_existing=False, retag=False, max_workers=1
    ):
        stream = _GuiLogStream(lambda line: self.root.after(0, self._handle_output_line, line))
        rc = 0
        try:
            with redirect_stdout(stream), redirect_stderr(stream):
                yt2mp3.run_download(
                    url,
                    out_dir=out,
                    playlist_mode=mode,
                    media_format=fmt,
                    cancel_event=self.cancel_event,
                    embed_thumbnail=embed_thumbnail,
                    normalize=normalize,
                    metadata=metadata,
                    proxy=self.proxy_var.get() if self.proxy_enabled_var.get() else None,
                    user_agent=resolve_user_agent_value(self.user_agent_var.get()) if self.user_agent_enabled_var.get() else None,
                    skip_existing=skip_existing,
                    retag=retag,
                    max_workers=self.workers_var.get(),
                    cookies_from_browser=self.cookies_browser_var.get() if self.cookies_enabled_var.get() else None,
                    cookiefile=self.cookies_file_var.get() if self.cookies_enabled_var.get() else None,
                )
        except yt2mp3.DownloadCancelled:
            rc = 130
        except SystemExit as e:
            rc = e.code if isinstance(e.code, int) else 1
        except Exception as e:  # noqa: BLE001
            self.root.after(0, self._log, f"WYJĄTEK: {e}")
            rc = 1
        finally:
            stream.flush()
            self.worker_thread = None
            self.root.after(0, self._finished, rc, retag)

    def _finished(self, rc, retag=False):
        self.progress.stop()
        self.progress.configure(mode="determinate")
        self.download_btn.configure(state="normal")
        self.cancel_btn.configure(state="disabled")

        if self.cancel_event.is_set() or rc == 130:
            self.progress["value"] = 0.0
            self.progress_label.configure(text="0%")
            self._set_badge(t("badge_stopped", self.lang), PALETTE["warning"])
            self.status_var.set(t("msg_stopped", self.lang) if not retag else "Retagowanie przerwane.")
            return

        if rc == 0:
            self.progress["value"] = 100.0
            self.progress_label.configure(text="100%")
            self._set_badge(t("badge_ready", self.lang), PALETTE["success"])
            if retag:
                self.status_var.set("Retagowanie zakończone pomyślnie.")
                self._log("Retagowanie zakończone pomyślnie.")
            else:
                self.status_var.set(t("log_success_download", self.lang))
                self._log(t("log_success_download", self.lang))
                self._refresh_history()
                messagebox.showinfo(t("dialog_success_title", self.lang), t("dialog_success_msg", self.lang))
        else:
            self.progress["value"] = 0.0
            self.progress_label.configure(text="0%")
            self._set_badge(t("dialog_error_title", self.lang), PALETTE["error"])
            self.status_var.set(t("log_error_download", self.lang, rc=rc))
            self._log(t("log_error_download", self.lang, rc=rc))
            messagebox.showerror(t("dialog_error_title", self.lang), t("dialog_error_cli", self.lang, rc=rc))

    def _retag_file(self):
        if self.worker_thread is not None and self.worker_thread.is_alive():
            return
        path = filedialog.askopenfilename(
            title="Wybierz plik MP3/MP4 do retagu",
            filetypes=[("Audio/Wideo", "*.mp3 *.mp4 *.m4a *.wav *.aac *.opus *.flac"), ("Wszystkie pliki", "*.*")],
        )
        if not path:
            return

        metadata = None
        if self.meta_enabled_var.get():
            metadata = {key: var.get().strip() for key, var in self.meta_vars.items()}
            metadata = {k: v for k, v in metadata.items() if v}

        self._clear_log()
        self.download_btn.configure(state="disabled")
        self.cancel_btn.configure(state="normal")
        self._set_badge(t("status_downloading", self.lang), PALETTE["info"])
        self.status_var.set("Retagowanie pliku…")
        self.progress.configure(mode="indeterminate", value=0.0)
        self.progress.start(12)

        self.worker_thread = threading.Thread(
            target=self._run_backend,
            kwargs={
                "url": path,
                "out": str(Path.home() / "mp3"),
                "mode": "auto",
                "fmt": "mp3",
                "embed_thumbnail": False,
                "normalize": False,
                "metadata": metadata,
                "skip_existing": False,
                "retag": True,
                "max_workers": self.workers_var.get() if self.workers_enabled_var.get() else 1,
                "cookies_from_browser": self.cookies_browser_var.get() if self.cookies_enabled_var.get() else None,
                "cookiefile": self.cookies_file_var.get() if self.cookies_enabled_var.get() else None,
            },
            daemon=True,
        )
        self.worker_thread.start()

    def _cancel(self):
        if self.worker_thread is not None and self.worker_thread.is_alive():
            self.cancel_event.set()
            self.cancel_btn.configure(state="disabled")
            self.status_var.set("Zatrzymywanie pobierania…")
            self._clear_log()
            self._log(">>> Stop: zatrzymywanie pobierania…")

    def _on_close(self):
        if self.worker_thread is not None and self.worker_thread.is_alive():
            if not messagebox.askokcancel(t("dialog_exit", self.lang), t("dialog_exit", self.lang)):
                return
            self.cancel_event.set()
        self.root.destroy()


def main():
    root = tk.Tk()
    Yt2Mp3Gui(root)
    root.mainloop()


if __name__ == "__main__":
    main()
