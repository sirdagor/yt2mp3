# yt2mp3 — Konwerter audio/wideo z dowolnego serwisu (yt-dlp)

Desktop tool for downloading audio/video from **any service supported by yt-dlp** (YouTube, Spotify, Twitch, Kick, Vimeo, Facebook, Instagram and hundreds more) and saving it as high-quality MP3 (VBR, `-q:a 0`).

## Features

- **Any yt-dlp-supported service** — paste a URL from YouTube, Spotify, Twitch, Kick, Vimeo, Facebook, Instagram, SoundCloud, etc. yt-dlp handles the extraction natively.
- **Single video/track** → one MP3/MP4 file
- **Playlist** → each track as a separate MP3 with `NN - Title.mp3` naming inside a playlist folder. Parallel downloads are supported via the **"Użyj wątków dla playlisty"** checkbox (1–16 threads) in GUI or `--workers N` in CLI (default `4`, only applies to playlists).
- **YouTube Mix (`list=RD...`)** → automatically downloads only the linked track by default (use `--playlist` to download the entire Mix)
- **Video with chapters** → split into per-chapter MP3s via `yt-dlp --split-chapters`
- **Video without chapters, but with timestamps in description** → parses `MM:SS` / `HH:MM:SS` from the description, downloads full audio to a temp folder, then cuts with `ffmpeg` into individual MP3s with title + track metadata; temp file is deleted afterwards
- **Cover art (thumbnail) embedded in ID3 tags** — service thumbnail is downloaded and embedded into MP3 via ffmpeg (`--embed-thumbnail` on by default, `--no-thumbnail` to disable)
- **Loudness normalization** — optional `ffmpeg loudnorm` (-16 LUFS / LRA 11 / TP -1.5) via `--normalize` flag
- **Full ID3 / MP4 metadata** — artist, album, genre, year, comment, composer, track number embedded via ffmpeg (`--artist`, `--album`, `--genre`, `--year`, `--comment`; GUI fields also available). Metadata is **automatically extracted** from yt-dlp info and the video description (patterns like `Artist: ...`, `Album: ...`, `Genre: ...`, `Year: ...`, `℗ 2024`), title separator (`Artist - Title`), uploader name, and `upload_date`. CLI values take precedence over auto-extracted ones.
- **Spotify (hybrid mode)**:
  - If `spotdl` is installed (`pip install spotdl`), handles single tracks, albums, and playlists via `spotdl`
  - Without `spotdl`, single tracks are resolved from Spotify metadata and downloaded via `yt-dlp` (`ytsearch1:Artist - Title`)
- **Live streams (Twitch, Kick, YouTube LIVE, …)** → recorded via ffmpeg until you click Stop
- **Modern dark-mode GUI** (`tkinter` / `ttk` `clam`, embedded `yt2mp3` backend — works standalone in `.exe`):
  - URL input with **Wklej** (Paste), **Wyczyść** (Clear), and `Enter` key support
  - Link mode selector (**Auto**, **Tylko 1 utwór**, **Cała lista / Mix**)
  - Folder picker + **Otwórz folder** (Open folder) button
  - Real-time `%` progress bar with item counter (`Plik X z Y`), speed, ETA, and filename
  - Color-coded live event log, status badge (`Pobieranie X/Y`), and **Stop** button (interrupts download, `ffmpeg` postprocessing, and `spotdl`)
  - Remembers `output_folder` and `playlist_mode` in `yt2mp3_config.json` (saved next to `.exe` when packaged)
- **CLI** with `--out`, `--no-playlist`, and `--playlist` flags

## Requirements

- Python 3.8+
- `yt-dlp` — `pip install yt-dlp`
- `ffmpeg` — must be available in `PATH` (or in standard Windows / WinGet locations)
  - Windows: `winget install ffmpeg` or `choco install ffmpeg` or https://ffmpeg.org/download.html
  - Linux: `sudo apt install ffmpeg` (or your distro's equivalent)
- `tkinter` (usually bundled with Python; on Linux may need `sudo apt install python3-tk`)
- Optional: `spotdl` — `pip install spotdl` (required only for full Spotify playlists/albums)

## Project structure

```
C:\AI\mp3\
├── yt2mp3/            # Backend pakiet (yt-dlp + ffmpeg + Spotify hybrid)
│   ├── __init__.py    # Main entry point — orchestration + re-eksporty publicznego API
│   ├── __main__.py    # Pozwala na `python -m yt2mp3`
│   ├── metadata.py    # Pure: safe_name, time_to_seconds, extract_metadata_from_info,
│   │                   #    parse_description_timestamps, build_metadata_args, merge_metadata
│   ├── history.py     # Pure: DEFAULT_OUT, TEMP_SUBDIR, USER_AGENTS, rotate_user_agent, is_duplicate
│   ├── ffmpeg_utils.py # Pure: find_ffmpeg, download_thumbnail, _no_window_kwargs
│   ├── spotify_utils.py # Pure: is_spotify_url, is_twitch_url, is_youtube_mix_with_video,
│   │                    #    get_spotify_resource_type, find_spotdl_command,
│   │                    #    parse_spotify_track_html, fetch_spotify_track_metadata,
│   │                    #    _format_download_error
│   └── yt_dlp_utils.py # Pure: _build_ydl_opts, _YdlLogger
├── yt2mp3_gui.py      # Modern desktop GUI (tkinter/ttk, embeds yt2mp3)
├── yt2mp3_gui.spec    # PyInstaller build specification
├── yt2mp3_config.json # Auto-generated: remembers output folder and link mode
├── .gitignore         # Ignores build/, dist/, __pycache__/, and local config
├── tests/
│   └── unit_tests.py  # Unit tests (no network required)
├── README.md          # This file (English)
└── README.pl.md       # Polish documentation
```

## Quick start

### GUI (recommended)

```powershell
python C:\AI\mp3\yt2mp3_gui.py
```

1. Paste a YouTube or Spotify URL
2. Choose link mode (`Auto`, single track, or full playlist/Mix)
3. Choose the output folder (remembered between runs)
4. Click **Pobierz MP3** (or press `Enter`)
5. Watch the progress bar (`Plik X z Y`) and live logs; click **Stop** to interrupt

### CLI

```powershell
python -m yt2mp3 "https://youtube.com/watch?v=..."
python -m yt2mp3 --out D:\Muzyka "https://youtube.com/playlist?list=..."
python -m yt2mp3 --no-playlist "https://youtube.com/watch?v=...&list=..."
python -m yt2mp3 --playlist "https://youtube.com/watch?v=...&list=RD..."
python -m yt2mp3 "https://open.spotify.com/track/..."
python -m yt2mp3 --no-thumbnail --normalize "https://youtube.com/watch?v=..."
python -m yt2mp3 "https://kick.com/..."
python -m yt2mp3 --artist "Artysta" --album "Album" --genre "Rock" --year 2024 --comment "Ulubione" "https://youtube.com/watch?v=..."
python -m yt2mp3 --format mp4 "https://vimeo.com/..."
python -m yt2mp3 --proxy "http://127.0.0.1:8080" --user-agent "Mozilla/5.0 ..." "https://youtube.com/watch?v=..."
python -m yt2mp3 --urls-file urls.txt
python -m yt2mp3 --skip-existing --force "https://youtube.com/watch?v=..."
python -m yt2mp3 --workers 4 "https://youtube.com/playlist?list=PL..."
python -m yt2mp3 --retag downloaded_song.mp3 --artist "New Artist" --album "New Album"
```

## Build standalone .exe (Windows only)

```powershell
pip install pyinstaller
pyinstaller C:\AI\mp3\yt2mp3_gui.spec
```
Result: `dist\yt2mp3_gui.exe`

### GUI options

- **Osadź okładkę (ID3)** — pobiera miniaturę z YouTube i zapisuje ją w tagach ID3 MP3 (domyślnie włączone)
- **Normalizuj głośność (loudnorm)** — stosuje ffmpeg `loudnorm=I=-16:LRA=11:TP=-1.5` dla jednolitego poziomu głośności
- **Motyw ciemny / jasny** — przełącznik w prawym górnym rogu okna, zapisywany w `yt2mp3_config.json`
- **🏷️ Retaguj plik** — dodaje/aktualizuje metadane (artysta, album, gatunek, rok, komentarz) w istniejącym pliku MP3/MP4 bez ponownego pobierania. Przydatne dla plików pobranych wcześniej, które nie miały tagów ID3.
- **Język z flagą** — przycisk języka (🇺🇸 English / 🇪🇸 Español / 🇵🇱 Polski) w nagłówku obok przełącznika ciemny/jasny
- **Ukryte uwagi techniczne** — ostrzeżenia yt-dlp o deno/EJS challenge solver nie zaśmiecają logu; dostępne przez przycisk **⚠️ Uwagi techniczne**
- **Ciemne selectboxy** — pola wyboru formatu, proxy i user-agent są czytelne w trybie ciemnym
- **Wątki dla playlisty** — checkbox "Użyj wątków dla playlisty" odblokowuje Spinbox 1–16 wątków. Aktywny tylko gdy wybrany jest tryb "Cała lista / Mix". Gdy odznaczony — pobieranie playlisty idzie sekwencyjnie. Zapisywane w `yt2mp3_config.json`.

## Retagowanie istniejących plików

Jeśli pobrałeś pliki przed poprawkami metadanych i nie mają one tagów ID3 (np. `ffprobe` pokazuje tylko `TAG:encoder`), użyj przycisku **🏷️ Retaguj plik** w GUI lub `--retag` w CLI:

```powershell
python -m yt2mp3 --retag plik.mp3 --artist "Artysta" --album "Album"
```

Metadane są zapisywane przez systemowy folder tymczasowy, więc działają również na dyskach sieciowych i zewnętrznych (np. `Y:\`), gdzie poprzednio ffmpeg zgłaszał błąd zapisu.

## How splitting & sources work

| Source | Behaviour |
|--------|-----------|
| YouTube playlist (`list=PL...`) | `NN - Title.mp3` per video in `<playlist_name>/` |
| YouTube Mix (`list=RD...` + `v=`) | Single track by default; full Mix with `--playlist` |
| Single video + chapters | One MP3 per chapter in `<video_title>/` |
| Single video + timestamps in description | One MP3 per timestamp segment in `<video_title>/`; temp file cleaned up |
| Single video, nothing else | Single MP3 in output root |
| Spotify track (without `spotdl`) | Metadata resolved from Spotify, audio downloaded via `ytsearch1:` |
| Spotify track/album/playlist (with `spotdl`) | Downloaded and tagged via `spotdl` |

All YouTube audio is encoded with `libmp3lame -q:a 0` (highest VBR quality).

## New features

### Batch URL file (`--urls-file`)
Process multiple URLs from a text file (one per line):
```powershell
python -m yt2mp3 --urls-file urls.txt
```

### Duplicate detection (`--skip-existing` / `--force`)
Skip download if a file with the same title/artist already exists in the output folder. `--force` overwrites existing files:
```powershell
python -m yt2mp3 --skip-existing "https://youtube.com/watch?v=..."
python -m yt2mp3 --skip-existing --force "https://youtube.com/watch?v=..."
```

### Retag existing file (`--retag`)
Update metadata (artist, album, genre, year, comment) and optionally cover art in an existing MP3/MP4 without re-downloading:
```powershell
python -m yt2mp3 --retag downloaded_song.mp3 --artist "New Artist" --album "New Album"
```

### Proxy and User-Agent (`--proxy` / `--user-agent`)
Bypass YouTube restrictions via proxy server and rotated User-Agent:
```powershell
python -m yt2mp3 --proxy "http://127.0.0.1:8080" --user-agent "Mozilla/5.0 ..." "https://youtube.com/watch?v=..."
```

### Cookies from browser (`--cookies-from-browser`)
Some services (e.g. Reddit) now require authentication. Load cookies from your browser:
```powershell
python -m yt2mp3 --cookies-from-browser chrome "https://www.reddit.com/r/..."
```
Supported browsers: `chrome`, `firefox`, `edge`, `safari`, `opera`, `brave`, `vivaldi`.
In GUI: check **Use cookies from browser** and pick a browser from the dropdown.

### Cookies file (`--cookies`)
If reading cookies from the browser fails (e.g. browser is locked/open), export cookies to a `cookies.txt` file (e.g. via the "Get cookies.txt LOCALLY" browser extension) and pass the path:
```powershell
python -m yt2mp3 --cookies cookies.txt "https://www.reddit.com/r/..."
```
In GUI: check **Use cookies from browser**, enter the path to `cookies.txt`, or click **Browse…**.

### Download history (`downloads.json`)
Every download (success, error, duplicate, retag, live) is recorded in `downloads.json` next to the default output folder. The GUI has a "History" tab with preview and CSV export.

## License

Personal use. yt-dlp, ffmpeg, and spotdl retain their own licenses.

## Tests

Unit tests live in `tests/unit_tests.py` (**115 tests**) and cover:

- `time_to_seconds` — MM:SS and HH:MM:SS parsing
- `safe_name` — Windows-invalid characters, truncation, empty/None
- `parse_description_timestamps` — leading/trailing timestamps, mixed separators, sorting, empty input
- `is_youtube_mix_with_video` — Mix (`list=RD...`) vs regular playlists and single videos
- `handle_single_video` & `handle_playlist` — single video, chapters, description timestamps, and playlist flow with mocked `yt-dlp`/`ffmpeg`
- `cut_with_ffmpeg` — verifies ffmpeg is invoked once per segment
- Spotify support — URL/resource detection, HTML metadata parsing, `spotdl` preference, and `ytsearch1:` fallback
- Embedded backend & cancellation — `run_download` with `cancel_event`, `progress_hook` / `postprocessor_hook` interruption (`DownloadCancelled`), `_GuiLogStream`, and `get_app_dir` in frozen `.exe` mode
- GUI helpers — progress line & `[item] X/Y` parsing, CLI command building, config roundtrip, and log tag classification
- `progress_hook` — `eta` as `float` does not raise `ValueError: Unknown format code 'd'`
- `_build_ydl_opts` — no `extract_flat` key (prevented Reddit API 403 in `extract_info`)
- GUI cookies priority — `cookiefile` (`Y:/cookies.txt`) wins over browser cookies; fallback to browser when file missing

Privacy & security tests live in `tests/test_privacy.py` (**18 tests**) and cover:

- `noupdate = True` — yt-dlp auto-update is blocked
- Cookie log sanitization — only the cookie *file name* is logged, never the full path
- Error message sanitization — query strings (e.g. `?token=secret`) are stripped from URLs in logs
- URL validation — `file://`, `ftp://`, `javascript:`, `data:`, `about:`, `chrome://`, `edge://` schemes are blocked; only `http`/`https` allowed

Security tests live in `tests/test_security.py` (**34 tests**) and cover:

- SSRF: block localhost / private / link-local / multicast / non-public IP (SEC-01, SEC-02)
- URL scheme validation: only `http`/`https`, reject `http://` / `file://` / `data://` etc. (SEC-01, SEC-02)
- Redirect blocking: no auto-follow on thumbnail download (SEC-01, SEC-02)
- Size caps: thumbnail stream limit (SEC-01)
- URL validation for manifest & segments in Twitch live recording (SEC-02)
- Path traversal / symlink: secure temp file creation via `mkstemp` + atomic `os.replace` (SEC-03)
- Secret redaction: `cookiefile` masking in `ydl_opts` logs, URL query stripping (SEC-04, SEC-05)

Run them without network access (`yt-dlp` is stubbed):

```powershell
python -m unittest tests.unit_tests tests.test_privacy tests.test_security -v
```

## Building a standalone `.exe`

Create a single-file, windowed executable with PyInstaller:

```powershell
# Git Bash / MSYS:
./build_exe.sh

# PowerShell / cmd:
build_exe.bat

# Manually (any shell):
$PY = "C:\Users\sirda\.hermes\tools\python-3.14.9+20261021-win32-x64\python.exe"
& $PY -m PyInstaller --noconfirm --clean --onefile --windowed --paths C:\AI\mp3 yt2mp3_gui.py
```

The resulting `.exe` lands in `C:/AI/mp3/dist/yt2mp3_gui.exe` and remembers `output_folder` and `playlist_mode` in `yt2mp3_config.json` next to it.

## Progress output

During download `yt-dlp` prints progress to stdout (captured and parsed by the GUI progress bar):

```
[download]  45.2% of 12.34MiB at 1.23MiB/s ETA 00:15  video.mp4
[download] Zakończono pobieranie: video.mp4
```

Updates are throttled (min. 1% change or 1 second) so the log doesn't get flooded.

## Privacy & Security (facts from the code)

### No telemetry
The application does not send any user data, device information, or download history to external servers. There are no analytics modules, crash reporters, or installation identifiers in the code.

### Network
- Network traffic occurs only when downloading media via `yt-dlp` and when fetching metadata from Spotify (track page) or streaming Twitch HLS segments.
- The application does not auto-update `yt-dlp` or `spotdl` (`noupdate = True` in yt-dlp options). Dependency versions are locked in `requirements.lock`.
- Optional `cookies.txt` and browser cookies are passed directly to `yt-dlp`/`spotdl` as process arguments. They are not sent anywhere else.
- Network security: `file://`, `ftp://`, `javascript:`, `data:` and other dangerous schemes are blocked; only `http`/`https` allowed. Private / loopback / link-local / multicast IP addresses are blocked. Redirects are not auto-followed.

### Logs
- The application log may contain the cookie *file name* (e.g. `cookies.txt`), never the full path — only if cookie usage is enabled. Cookie contents are never logged.
- Error messages may contain the source URL. Do not share application logs with third parties if they contain sensitive addresses.
- URL query strings (e.g. `?token=secret`) are stripped from URLs in logs/error messages.

### Local files
- Download history (`downloads.json`) is stored locally in the application data directory. It is never sent outside the device.
- Temporary download and cover files are written to the system temp directory (unique names via `mkstemp`) and deleted after use. Temp files are atomically moved into place via `os.replace` after verifying the target is not a symlink.

### Security hardening (SEC-01 .. SEC-08)
- **SEC-01**: `download_thumbnail()` requires `https://`, blocks private IP schemes, no redirects, 2 MB stream size cap.
- **SEC-02**: `record_twitch_live_no_ads()` validates manifest URL scheme/host/IP, validates each segment URL after `urljoin()`, size limits on manifest and segments, no redirects.
- **SEC-03**: Secure temp files via `mkstemp` + `O_EXCL`, symlink refusal, atomic `os.replace`, cleanup in `finally`.
- **SEC-04**: Central `sanitize_url()` helper used in download history, GUI logs, and CSV export. `redact_error_message()` strips tokens/session IDs from error messages.
- **SEC-05**: `cookiefile` masked in `ydl_opts` logs (basename only / `<brak>`).
- **SEC-06**: `find_ffmpeg()` no longer scans Hermes agent directory; `YT2MP3_FFMPEG` env override; build config uses relative paths.
- **SEC-07**: `requirements.lock` with pinned versions (`yt-dlp==2026.12.12`, `browser-cookie3==0.20.1`, `pycryptodomex==3.24.2`).
- **SEC-08**: `tests/test_security.py` (34 tests) covering SSRF, redirect blocking, thumbnail validation, secret redaction, secure temp files, symlink refusal. `pip-audit` + SBOM in CI.

## Languages

The GUI supports **English (🇺🇸)**, **Español (🇪🇸)** and **Polski (🇵🇱)**. Click the language button in the top-right of the action bar to cycle between them; your choice is saved in `yt2mp3_config.json` and restored on next launch.
