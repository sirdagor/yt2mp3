# yt2mp3 — YouTube to MP3 converter

Desktop tool for downloading audio from YouTube and saving it as high-quality MP3 (VBR, `-q:a 0`).

## Features

- **Single video** → one MP3 file
- **Playlist** → each track as separate MP3 with `NN - Title.mp3` naming inside a playlist folder
- **Video with YouTube chapters** → split into per-chapter MP3s via `yt-dlp --split-chapters`
- **Video without chapters, but with timestamps in description** → parses `MM:SS` / `HH:MM:SS` from the description, downloads full audio to a temp folder, then cuts with `ffmpeg` into individual MP3s with title + track metadata; temp file is deleted afterwards
- **No chapters, no timestamps** → falls back to a single MP3
- **GUI** (tkinter) with URL input, folder picker, live logs, cancel button, and remembered output folder (`yt2mp3_config.json`)
- **CLI** with `--out` flag for custom output directory

## Requirements

- Python 3.8+
- `yt-dlp` — `pip install yt-dlp`
- `ffmpeg` — must be available in `PATH`
  - Windows: `winget install ffmpeg` or `choco install ffmpeg` or https://ffmpeg.org/download.html
  - Linux: `sudo apt install ffmpeg` (or your distro's equivalent)
- `tkinter` (usually bundled with Python; on Linux may need `sudo apt install python3-tk`)

## Project structure

```
C:\AI\mp3\
├── yt2mp3.py          # CLI backend (yt-dlp + ffmpeg)
├── yt2mp3_gui.py      # Desktop GUI (tkinter)
├── yt2mp3_config.json # Auto-generated: remembers last output folder
└── README.md          # This file (English)
```

## Quick start

### GUI (recommended)

```powershell
python C:\AI\mp3\yt2mp3_gui.py
```

1. Paste a YouTube URL (single video or playlist)
2. Choose the output folder (remembered between runs)
3. Click **Pobierz MP3 / Download MP3**
4. Watch live logs; click **Anuluj / Cancel** to stop

### CLI

```powershell
python C:\AI\mp3\yt2mp3.py "https://youtube.com/watch?v=..."
python C:\AI\mp3\yt2mp3.py --out D:\Muzyka "https://youtube.com/playlist?list=..."
```

## Build standalone .exe (Windows only)

```powershell
pip install pyinstaller
pyinstaller --onefile --windowed C:\AI\mp3\yt2mp3_gui.py
```
Result: `dist\yt2mp3_gui.exe`

## How splitting works

| Source | Behaviour |
|--------|-----------|
| Playlist | `NN - Title.mp3` per video in `<playlist_name>/` |
| Single video + chapters | One MP3 per chapter in `<video_title>/` |
| Single video + timestamps in description | One MP3 per timestamp segment in `<video_title>/`; temp file cleaned up |
| Single video, nothing else | Single MP3 in output root |

All audio is encoded with `libmp3lame -q:a 0` (highest VBR quality).

## License

Personal use. yt-dlp and ffmpeg retain their own licenses.

## Tests

Unit tests live in `tests/unit_tests.py` and cover:

- `time_to_seconds` — MM:SS and HH:MM:SS parsing
- `safe_name` — Windows-invalid characters, truncation, empty/None
- `parse_description_timestamps` — leading/trailing timestamps, mixed separators, sorting, empty input
- `handle_single_video` fallback flow with mocked yt-dlp
- `cut_with_ffmpeg` — verifies ffmpeg is invoked once per segment

Run them without network access (yt-dlp is stubbed):

```powershell
python -m unittest tests.unit_tests -v
```

## Progress output

During download yt-dlp prints progress to stdout (captured by GUI logs):

```
[download]  45.2% of 12.34MiB at 1.23MiB/s ETA 00:15  video.mp4
[download] Zakończono pobieranie: video.mp4
```

Updates are throttled (min. 1% change or 1 second) so the log doesn't get flooded.