# yt2mp3 — konwerter YouTube do MP3

Narzędzie desktopowe do pobierania dźwięku z YouTube i zapisywania jako wysokiej jakości MP3 (VBR, `-q:a 0`).

## Funkcje

- **Pojedynczy film** → jeden plik MP3
- **Playlista** → każdy utwór jako osobny MP3 z nazwą `NN - Tytuł.mp3` w podfolderze playlisty
- **Film z rozdziałami YouTube** → podział na osobne MP3 per rozdział przez `yt-dlp --split-chapters`
- **Film bez rozdziałów, ale z timestampami w opisie** → parsowanie `MM:SS` / `HH:MM:SS` z opisu, pobranie pełnego audio do folderu tymczasowego, a następnie cięcie przez `ffmpeg` na osobne MP3 z metadanymi (tytuł, numer ścieżki); plik tymczasowy jest usuwany
- **Brak rozdziałów i timestampów** → fallback do pojedynczego pliku MP3
- **GUI** (tkinter) z polem URL, wyborem folderu, logami na żywo, przyciskiem Anuluj oraz zapamiętywanym folderem wynikowym (`yt2mp3_config.json`)
- **CLI** z flagą `--out` dla niestandardowego katalogu wyjściowego

## Wymagania

- Python 3.8+
- `yt-dlp` — `pip install yt-dlp`
- `ffmpeg` — musi być dostępne w `PATH`
  - Windows: `winget install ffmpeg` lub `choco install ffmpeg` lub https://ffmpeg.org/download.html
  - Linux: `sudo apt install ffmpeg` (lub odpowiednik dystrybucji)
- `tkinter` (zazwyczaj wbudowane w Python; na Linuxie czasem `sudo apt install python3-tk`)

## Struktura projektu

```
C:\AI\mp3\
├── yt2mp3.py          # Backend CLI (yt-dlp + ffmpeg)
├── yt2mp3_gui.py      # Aplikacja GUI (tkinter)
├── yt2mp3_config.json # Automatycznie generowane: pamięta ostatni folder wyjściowy
└── README.pl.md       # Ten plik (polski)
```

## Szybki start

### GUI (zalecane)

```powershell
python C:\AI\mp3\yt2mp3_gui.py
```

1. Wklej URL YouTube (pojedynczy film lub playlista)
2. Wybierz folder docelowy (zapamiętywany między uruchomieniami)
3. Kliknij **Pobierz MP3**
4. Obserwuj logi na żywo; kliknij **Anuluj** aby przerwać

### CLI

```powershell
python C:\AI\mp3\yt2mp3.py "https://youtube.com/watch?v=..."
python C:\AI\mp3\yt2mp3.py --out D:\Muzyka "https://youtube.com/playlist?list=..."
```

## Budowanie samodzielnego .exe (tylko Windows)

```powershell
pip install pyinstaller
pyinstaller --onefile --windowed C:\AI\mp3\yt2mp3_gui.py
```
Wynik: `dist\yt2mp3_gui.exe`

## Jak działa podział

| Źródło | Zachowanie |
|--------|------------|
| Playlista | `NN - Tytuł.mp3` na utwór w `<nazwa_playlisty>/` |
| Pojedynczy film + rozdziały | Jedno MP3 na rozdział w `<tytuł_filmu>/` |
| Pojedynczy film + timestampy w opisie | Jedno MP3 na segment w `<tytuł_filmu>/`; plik tymczasowy czyszczony |
| Pojedynczy film, nic innego | Jedno MP3 w folderze głównym |

Cały audio kodowane jest `libmp3lame -q:a 0` (najwyższa jakość VBR).

## Licencja

Użytek osobisty. yt-dlp i ffmpeg zachowują swoje własne licencje.

## Testy

Testy jednostkowe znajdują się w `tests/unit_tests.py` i pokrywają:

- `time_to_seconds` — parsowanie MM:SS i HH:MM:SS
- `safe_name` — znaki niedozwolone w Windows, obcinanie, pusty/None
- `parse_description_timestamps` — timestampy na początku i końcu linii, mieszane separatory, sortowanie, pusty opis
- `handle_single_video` — ścieżka fallback z zamockowanym yt-dlp
- `cut_with_ffmpeg` — weryfikacja wywołania ffmpeg raz na segment

Uruchomienie bez dostępu do sieci (yt-dlp jest zastępowane atrapą):

```powershell
python -m unittest tests.unit_tests -v
```

## Wyjście postępu

Podczas pobierania yt-dlp wypisuje postęp na standardowe wyjście (widoczne też w logach GUI):

```
[download]  45.2% of 12.34MiB at 1.23MiB/s ETA 00:15  video.mp4
[download] Zakończono pobieranie: video.mp4
```

Aktualizacje są ograniczane (min. 1% zmiany lub 1 sekundę), aby log nie był zalewany.