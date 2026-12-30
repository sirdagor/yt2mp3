# yt2mp3 — YouTube & Spotify to MP3 converter

Desktop tool for downloading audio from YouTube and Spotify and saving it as high-quality MP3 (VBR, `-q:a 0`).

## Features

- **Single YouTube video** → one MP3 file
- **YouTube playlist** → each track as a separate MP3 with `NN - Title.mp3` naming inside a playlist folder (fast `extract_flat` detection)
- **YouTube Mix (`list=RD...`)** → automatically downloads only the linked track by default (use `--playlist` to download the entire Mix)
- **Video with YouTube chapters** → split into per-chapter MP3s via `yt-dlp --split-chapters`
- **Video without chapters, but with timestamps in description** → parses `MM:SS` / `HH:MM:SS` from the description, downloads full audio to a temp folder, then cuts with `ffmpeg` into individual MP3s with title + track metadata; temp file is deleted afterwards
- **No chapters, no timestamps** → falls back to a single MP3
- **Spotify (hybrid mode)**:
  - If `spotdl` is installed (`pip install spotdl`), handles single tracks, albums, and playlists via `spotdl`
  - Without `spotdl`, single tracks (`open.spotify.com/track/...`) are resolved from Spotify metadata and downloaded via `yt-dlp` (`ytsearch1:Artist - Title`)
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
├── yt2mp3.py          # CLI backend (yt-dlp + ffmpeg + Spotify hybrid)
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
python C:\AI\mp3\yt2mp3.py "https://youtube.com/watch?v=..."
python C:\AI\mp3\yt2mp3.py --out D:\Muzyka "https://youtube.com/playlist?list=..."
python C:\AI\mp3\yt2mp3.py --no-playlist "https://youtube.com/watch?v=...&list=..."
python C:\AI\mp3\yt2mp3.py --playlist "https://youtube.com/watch?v=...&list=RD..."
python C:\AI\mp3\yt2mp3.py "https://open.spotify.com/track/..."
```

## Build standalone .exe (Windows only)

```powershell
pip install pyinstaller
pyinstaller C:\AI\mp3\yt2mp3_gui.spec
```
Result: `dist\yt2mp3_gui.exe`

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

## License

Personal use. yt-dlp, ffmpeg, and spotdl retain their own licenses.

## Tests

Unit tests live in `tests/unit_tests.py` (42 tests) and cover:

- `time_to_seconds` — MM:SS and HH:MM:SS parsing
- `safe_name` — Windows-invalid characters, truncation, empty/None
- `parse_description_timestamps` — leading/trailing timestamps, mixed separators, sorting, empty input
- `is_youtube_mix_with_video` — Mix (`list=RD...`) vs regular playlists and single videos
- `handle_single_video` & `handle_playlist` — single video, chapters, description timestamps, and playlist flow with mocked `yt-dlp`/`ffmpeg`
- `cut_with_ffmpeg` — verifies ffmpeg is invoked once per segment
- Spotify support — URL/resource detection, HTML metadata parsing, `spotdl` preference, and `ytsearch1:` fallback
- Embedded backend & cancellation — `run_download` with `cancel_event`, `progress_hook` / `postprocessor_hook` interruption (`DownloadCancelled`), `_GuiLogStream`, and `get_app_dir` in frozen `.exe` mode
- GUI helpers — progress line & `[item] X/Y` parsing, CLI command building, config roundtrip, and log tag classification

Run them without network access (`yt-dlp` is stubbed):

```powershell
python -m unittest tests.unit_tests -v
```

## Progress output

During download `yt-dlp` prints progress to stdout (captured and parsed by the GUI progress bar):

```
[download]  45.2% of 12.34MiB at 1.23MiB/s ETA 00:15  video.mp4
[download] Zakończono pobieranie: video.mp4
```

Updates are throttled (min. 1% change or 1 second) so the log doesn't get flooded.
