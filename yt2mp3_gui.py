#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
yt2mp3_gui.py
Nowoczesny desktopowy GUI (tkinter/ttk) dla yt2mp3 — działa na Windows i Linux.
Backend yt2mp3 jest wbudowany bezpośrednio przez import (działa również jako .exe z PyInstallera).

Uruchomienie:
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


def get_app_dir():
    """Zwraca katalog aplikacji (obok .exe przy PyInstallerze lub obok skryptu)."""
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


def parse_progress_line(line):
    """Wyciąga dane postępu z linii stdout yt2mp3.py lub zwraca None."""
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
    """Wyciąga numer bieżącego pliku i całkowitą liczbę plików z linii `[item] x/y`."""
    match = ITEM_RE.match((line or "").strip())
    if not match:
        return None
    return {
        "index": int(match.group("idx")),
        "total": int(match.group("total")),
        "name": (match.group("name") or "").strip(),
    }


def parse_live_progress_line(line):
    """Wyciąga dane postępu dla transmisji na żywo z linii `[download] LIVE ...`."""
    match = LIVE_PROGRESS_RE.match((line or "").strip())
    if not match:
        return None
    return {
        "downloaded": match.group("downloaded"),
        "speed": match.group("speed"),
        "file": match.group("file"),
    }


def build_cli_command(cli_script, url, out, playlist_mode="auto", python_exe=None, media_format="mp3"):
    """Buduje listę argumentów CLI dla yt2mp3.py na podstawie wybranego trybu i formatu."""
    cmd = [python_exe or sys.executable, str(cli_script), url, "--out", out]
    if playlist_mode == "single":
        cmd.append("--no-playlist")
    elif playlist_mode == "playlist":
        cmd.append("--playlist")
    if media_format == "mp4":
        cmd.extend(["--format", "mp4"])
    return cmd


def load_config(config_path=CONFIG_FILE):
    """Wczytuje konfigurację z pliku JSON; w razie błędu zwraca pusty słownik."""
    try:
        if Path(config_path).exists():
            data = json.loads(Path(config_path).read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except (OSError, json.JSONDecodeError):
        pass
    return {}


def save_config(config_path, data):
    """Zapisuje konfigurację do pliku JSON (ignoruje błędy zapisu)."""
    try:
        Path(config_path).write_text(
            json.dumps(data, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except OSError:
        pass


def classify_log_tag(text):
    """Dobiera tag kolorystyczny dla linii logu."""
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
    """Strumień tekstowy przekazujący linie stdout/stderr na żywo do GUI."""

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
    """Nowoczesne okno aplikacji YT2MP3 oparte na ttk (motyw clam, tryb ciemny)."""

    def __init__(self, root):
        self.root = root
        self.root.title("YT2MP3 — YouTube, Spotify & Twitch")
        self.root.geometry("820x640")
        self.root.minsize(680, 520)
        self.root.configure(bg=PALETTE["bg"])

        self.worker_thread = None
        self.cancel_event = threading.Event()
        self.current_item = None
        self.total_items = None
        self.config = load_config(CONFIG_FILE)

        self._setup_styles()
        self._build_ui()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _setup_styles(self):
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

    def _make_card(self, parent):
        outer = tk.Frame(parent, bg=PALETTE["border"], padx=1, pady=1)
        inner = ttk.Frame(outer, style="Card.TFrame", padding=(14, 12))
        inner.pack(fill="both", expand=True)
        return outer, inner

    def _build_ui(self):
        container = ttk.Frame(self.root, style="App.TFrame", padding=(18, 16))
        container.pack(fill="both", expand=True)

        # Nagłówek
        header = ttk.Frame(container, style="App.TFrame")
        header.pack(fill="x", pady=(0, 12))
        header_left = ttk.Frame(header, style="App.TFrame")
        header_left.pack(side="left", fill="x", expand=True)
        ttk.Label(header_left, text="YT2MP3", style="Title.TLabel").pack(anchor="w")
        ttk.Label(
            header_left,
            text="Pobieranie audio (MP3) lub wideo (MP4) z YouTube, Spotify i Twitch",
            style="Subtitle.TLabel",
        ).pack(anchor="w", pady=(2, 0))

        self.badge_var = tk.StringVar(value="Gotowy")
        self.badge_label = ttk.Label(header, textvariable=self.badge_var, style="Badge.TLabel")
        self.badge_label.pack(side="right", anchor="n")

        # Karta 1: Źródło YouTube i tryb playlisty
        url_card, url_inner = self._make_card(container)
        url_card.pack(fill="x", pady=(0, 10))

        ttk.Label(url_inner, text="Źródło (YouTube / Spotify / Twitch)", style="CardTitle.TLabel").pack(anchor="w")
        url_row = ttk.Frame(url_inner, style="CardInner.TFrame")
        url_row.pack(fill="x", pady=(8, 8))

        self.url_var = tk.StringVar()
        self.url_entry = ttk.Entry(url_row, textvariable=self.url_var, style="Modern.TEntry")
        self.url_entry.pack(side="left", fill="x", expand=True)
        self.url_entry.bind("<Return>", lambda _e: self._start_download())
        ttk.Button(url_row, text="Wklej", style="Secondary.TButton", command=self._paste).pack(
            side="left", padx=(8, 0)
        )
        ttk.Button(url_row, text="Wyczyść", style="Secondary.TButton", command=lambda: self.url_var.set("")).pack(
            side="left", padx=(6, 0)
        )

        mode_row = ttk.Frame(url_inner, style="CardInner.TFrame")
        mode_row.pack(fill="x")
        ttk.Label(mode_row, text="Tryb linku:", style="Muted.TLabel").pack(side="left", padx=(0, 10))
        self.playlist_mode_var = tk.StringVar(value=self.config.get("playlist_mode", "auto"))
        for value, label in (
            ("auto", "Auto (playlisty całe, Mix jako 1 utwór)"),
            ("single", "Tylko 1 utwór (--no-playlist)"),
            ("playlist", "Cała lista / Mix (--playlist)"),
        ):
            ttk.Radiobutton(
                mode_row,
                text=label,
                value=value,
                variable=self.playlist_mode_var,
                style="Modern.TRadiobutton",
            ).pack(side="left", padx=(0, 12))

        format_row = ttk.Frame(url_inner, style="CardInner.TFrame")
        format_row.pack(fill="x", pady=(6, 0))
        ttk.Label(format_row, text="Format:", style="Muted.TLabel").pack(side="left", padx=(0, 10))
        self.format_var = tk.StringVar(value=self.config.get("media_format", "mp3"))
        for value, label in (
            ("mp3", "Audio (MP3)"),
            ("mp4", "Wideo (MP4)"),
        ):
            ttk.Radiobutton(
                format_row,
                text=label,
                value=value,
                variable=self.format_var,
                command=self._update_download_button_label,
                style="Modern.TRadiobutton",
            ).pack(side="left", padx=(0, 12))

        # Karta 2: Folder docelowy
        folder_card, folder_inner = self._make_card(container)
        folder_card.pack(fill="x", pady=(0, 12))

        ttk.Label(folder_inner, text="Folder docelowy", style="CardTitle.TLabel").pack(anchor="w")
        folder_row = ttk.Frame(folder_inner, style="CardInner.TFrame")
        folder_row.pack(fill="x", pady=(8, 0))

        default_dir = self.config.get("output_folder", str(Path.home() / "mp3"))
        self.folder_var = tk.StringVar(value=default_dir)
        self.folder_entry = ttk.Entry(folder_row, textvariable=self.folder_var, style="Modern.TEntry")
        self.folder_entry.pack(side="left", fill="x", expand=True)
        ttk.Button(folder_row, text="Przeglądaj…", style="Secondary.TButton", command=self._browse).pack(
            side="left", padx=(8, 0)
        )
        ttk.Button(folder_row, text="Otwórz folder", style="Secondary.TButton", command=self._open_folder).pack(
            side="left", padx=(6, 0)
        )

        # Przyciski akcji i pasek postępu
        action_row = ttk.Frame(container, style="App.TFrame")
        action_row.pack(fill="x", pady=(0, 8))

        self.download_btn = ttk.Button(
            action_row, text="Pobierz MP3", style="Primary.TButton", command=self._start_download
        )
        self.download_btn.pack(side="left")
        self._update_download_button_label()

        self.cancel_btn = ttk.Button(
            action_row, text="Stop", style="Stop.TButton", command=self._cancel, state="disabled"
        )
        self.cancel_btn.pack(side="left", padx=(8, 0))

        ttk.Button(action_row, text="Wyczyść logi", style="Secondary.TButton", command=self._clear_log).pack(
            side="right"
        )

        self.status_var = tk.StringVar(value="Wklej link YouTube, Spotify lub Twitch i kliknij „Pobierz”.")
        ttk.Label(container, textvariable=self.status_var, style="Status.TLabel").pack(anchor="w", pady=(0, 4))

        self.progress = ttk.Progressbar(
            container, mode="determinate", maximum=100.0, value=0.0, style="Modern.Horizontal.TProgressbar"
        )
        self.progress.pack(fill="x", pady=(0, 12))

        # Logi
        log_card, log_inner = self._make_card(container)
        log_card.pack(fill="both", expand=True)

        ttk.Label(log_inner, text="Dziennik zdarzeń", style="CardTitle.TLabel").pack(anchor="w", pady=(0, 6))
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

    def _update_download_button_label(self):
        fmt = (self.format_var.get() or "mp3").upper()
        self.download_btn.configure(text=f"Pobierz {fmt}")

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

    def _log(self, text):
        tag = classify_log_tag(text)
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n", tag)
        self.log.see("end")
        self.log.configure(state="disabled")

    def _clear_log(self):
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")

    def _handle_output_line(self, line):
        item = parse_item_line(line)
        if item:
            self.current_item = item["index"]
            self.total_items = item["total"]
            self._set_badge(f"Pobieranie {self.current_item}/{self.total_items}", PALETTE["info"])
            if item["name"]:
                self.progress.stop()
                self.progress.configure(mode="determinate", maximum=100.0)
                self.progress["value"] = (self.current_item / max(1, self.total_items)) * 100.0
                self.status_var.set(
                    f"Plik {self.current_item} z {self.total_items} • Cięcie ffmpeg • {item['name']}"
                )
            else:
                self.status_var.set(f"Plik {self.current_item} z {self.total_items}…")
                self._log(f">>> Plik {self.current_item} z {self.total_items}")
            return

        self._log(line)
        live = parse_live_progress_line(line)
        if live:
            if str(self.progress.cget("mode")) != "indeterminate":
                self.progress.configure(mode="indeterminate")
                self.progress.start(12)
            self._set_badge("LIVE", PALETTE["accent"])
            prefix = (
                f"Plik {self.current_item} z {self.total_items} • "
                if self.current_item and self.total_items
                else ""
            )
            self.status_var.set(f"{prefix}LIVE • {live['downloaded']} • {live['speed']} • {live['file']}")
            return

        parsed = parse_progress_line(line)
        if parsed:
            if str(self.progress.cget("mode")) != "determinate":
                self.progress.stop()
                self.progress.configure(mode="determinate", maximum=100.0)
            self.progress["value"] = parsed["pct"]
            prefix = (
                f"Plik {self.current_item} z {self.total_items} • "
                if self.current_item and self.total_items
                else ""
            )
            self.status_var.set(
                f"{prefix}{parsed['pct']:.1f}% • {parsed['speed']} • ETA {parsed['eta']} • {parsed['file']}"
            )
        elif line.startswith("Analizuję URL:"):
            self.status_var.set("Analizowanie adresu URL…")
        elif line.startswith(("Wykryto playlistę:", "Wykryto utwór Spotify:", "Spotify:")):
            self.status_var.set(line)
        elif line.startswith("[download] Zakończono"):
            self.progress["value"] = 100.0
            prefix = (
                f"Plik {self.current_item} z {self.total_items} • "
                if self.current_item and self.total_items
                else ""
            )
            self.status_var.set(f"{prefix}Konwersja do MP3 (ffmpeg)…")

    def _start_download(self):
        if self.worker_thread is not None and self.worker_thread.is_alive():
            return
        url = self.url_var.get().strip()
        if not url:
            messagebox.showwarning("Uwaga", "Wklej URL YouTube, Spotify lub Twitch.")
            return
        out = self.folder_var.get().strip()
        if not out:
            messagebox.showwarning("Uwaga", "Wybierz folder docelowy.")
            return

        mode = self.playlist_mode_var.get()
        fmt = self.format_var.get()
        self.cancel_event.clear()
        self.current_item = None
        self.total_items = None
        self.download_btn.configure(state="disabled")
        self.cancel_btn.configure(state="normal")
        self._set_badge("Pobieranie…", PALETTE["info"])
        self.status_var.set("Uruchamianie…")
        self.progress.configure(mode="indeterminate", value=0.0)
        self.progress.start(12)

        save_config(CONFIG_FILE, {"output_folder": out, "playlist_mode": mode, "media_format": fmt})
        self._log(f">>> Start: {url}")
        self._log(f">>> Folder: {out} | Tryb: {mode} | Format: {fmt.upper()}")

        self.worker_thread = threading.Thread(
            target=self._run_backend, args=(url, out, mode, fmt), daemon=True
        )
        self.worker_thread.start()

    def _run_backend(self, url, out, mode, fmt):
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
            self.root.after(0, self._finished, rc)

    def _finished(self, rc):
        self.progress.stop()
        self.progress.configure(mode="determinate")
        self.download_btn.configure(state="normal")
        self.cancel_btn.configure(state="disabled")

        if self.cancel_event.is_set() or rc == 130:
            self.progress["value"] = 0.0
            self._set_badge("Zatrzymano", PALETTE["warning"])
            self.status_var.set("Pobieranie zatrzymane przez użytkownika.")
            return

        if rc == 0:
            self.progress["value"] = 100.0
            self._set_badge("Gotowe", PALETTE["success"])
            self.status_var.set("Pobieranie zakończone pomyślnie.")
            self._log(">>> Gotowe!")
            messagebox.showinfo("Sukces", "Pobieranie zakończone pomyślnie.")
        else:
            self.progress["value"] = 0.0
            self._set_badge("Błąd", PALETTE["error"])
            self.status_var.set(f"Zakończono z błędem (kod {rc}).")
            self._log(f">>> Zakończone z kodem błędu {rc}")
            messagebox.showerror("Błąd", f"Pobieranie zakończone z błędem (kod {rc}). Zobacz dziennik zdarzeń.")

    def _cancel(self):
        if self.worker_thread is not None and self.worker_thread.is_alive():
            self.cancel_event.set()
            self.cancel_btn.configure(state="disabled")
            self.status_var.set("Zatrzymywanie pobierania…")
            self._log(">>> Stop: zatrzymywanie pobierania…")

    def _on_close(self):
        if self.worker_thread is not None and self.worker_thread.is_alive():
            if not messagebox.askokcancel("Wyjście", "Pobieranie trwa. Zakończyć i wyjść?"):
                return
            self.cancel_event.set()
        self.root.destroy()


def main():
    root = tk.Tk()
    Yt2Mp3Gui(root)
    root.mainloop()


if __name__ == "__main__":
    main()
