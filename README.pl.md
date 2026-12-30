# yt2mp3 — konwerter YouTube i Spotify do MP3

Narzędzie desktopowe do pobierania dźwięku z YouTube oraz Spotify i zapisywania jako wysokiej jakości MP3 (VBR, `-q:a 0`).

## Funkcje

- **Pojedynczy film YouTube** → jeden plik MP3
- **Playlista YouTube** → każdy utwór jako osobny MP3 z nazwą `NN - Tytuł.mp3` w podfolderze playlisty (szybkie wykrywanie przez `extract_flat`)
- **YouTube Mix (`list=RD...`)** → domyślnie pobiera tylko wskazany utwór (użyj `--playlist`, aby pobrać cały Mix)
- **Film z rozdziałami YouTube** → podział na osobne MP3 per rozdział przez `yt-dlp --split-chapters`
- **Film bez rozdziałów, ale z timestampami w opisie** → parsowanie `MM:SS` / `HH:MM:SS` z opisu, pobranie pełnego audio do folderu tymczasowego, a następnie cięcie przez `ffmpeg` na osobne MP3 z metadanymi (tytuł, numer ścieżki); plik tymczasowy jest usuwany
- **Brak rozdziałów i timestampów** → fallback do pojedynczego pliku MP3
- **Spotify (tryb hybrydowy)**:
  - Gdy zainstalowane jest `spotdl` (`pip install spotdl`), obsługuje pojedyncze utwory, albumy i playlisty przez `spotdl`
  - Bez `spotdl` pojedyncze utwory (`open.spotify.com/track/...`) są rozpoznawane z metadanych Spotify i pobierane przez `yt-dlp` (`ytsearch1:Wykonawca - Tytuł`)
- **Nowoczesne GUI w trybie ciemnym** (`tkinter` / `ttk` `clam`, z wbudowanym backendem `yt2mp3` — działa samodzielnie w `.exe`):
  - Pole URL z przyciskami **Wklej**, **Wyczyść** i obsługą klawisza `Enter`
  - Przełącznik trybu linku (**Auto**, **Tylko 1 utwór**, **Cała lista / Mix**)
  - Wybór folderu + przycisk **Otwórz folder**
  - Realny pasek postępu `%` z licznikiem plików (`Plik X z Y`), prędkością, ETA i nazwą pliku
  - Kolorowany dziennik zdarzeń, badge statusu (`Pobieranie X/Y`) oraz przycisk **Stop** (przerywa pobieranie, postprocessing `ffmpeg` oraz `spotdl`)
  - Zapamiętywanie `output_folder` i `playlist_mode` w `yt2mp3_config.json` (zapisywanym obok `.exe`)
- **CLI** z flagami `--out`, `--no-playlist` oraz `--playlist`

## Wymagania

- Python 3.8+
- `yt-dlp` — `pip install yt-dlp`
- `ffmpeg` — musi być dostępne w `PATH` (lub w standardowych lokalizacjach Windows / WinGet)
  - Windows: `winget install ffmpeg` lub `choco install ffmpeg` lub https://ffmpeg.org/download.html
  - Linux: `sudo apt install ffmpeg` (lub odpowiednik dystrybucji)
- `tkinter` (zazwyczaj wbudowane w Python; na Linuxie czasem `sudo apt install python3-tk`)
- Opcjonalnie: `spotdl` — `pip install spotdl` (wymagane tylko do całych playlist i albumów ze Spotify)

## Struktura projektu

```
C:\AI\mp3\
├── yt2mp3.py          # Backend CLI (yt-dlp + ffmpeg + obsługa Spotify)
├── yt2mp3_gui.py      # Nowoczesna aplikacja GUI (tkinter/ttk, wbudowany yt2mp3)
├── yt2mp3_gui.spec    # Konfiguracja budowania PyInstaller
├── yt2mp3_config.json # Automatycznie generowane: pamięta folder i tryb linku
├── .gitignore         # Ignoruje build/, dist/, __pycache__/ i lokalny config
├── tests/
│   └── unit_tests.py  # Testy jednostkowe (bez dostępu do sieci)
├── README.md          # Dokumentacja (angielski)
└── README.pl.md       # Ten plik (polski)
```

## Szybki start

### GUI (zalecane)

```powershell
python C:\AI\mp3\yt2mp3_gui.py
```

1. Wklej URL YouTube lub Spotify
2. Wybierz tryb linku (`Auto`, pojedynczy utwór lub cała lista/Mix)
3. Wybierz folder docelowy (zapamiętywany między uruchomieniami)
4. Kliknij **Pobierz MP3** (lub naciśnij `Enter`)
5. Obserwuj pasek postępu (`Plik X z Y`) i logi na żywo; kliknij **Stop**, aby przerwać

### CLI

```powershell
python C:\AI\mp3\yt2mp3.py "https://youtube.com/watch?v=..."
python C:\AI\mp3\yt2mp3.py --out D:\Muzyka "https://youtube.com/playlist?list=..."
python C:\AI\mp3\yt2mp3.py --no-playlist "https://youtube.com/watch?v=...&list=..."
python C:\AI\mp3\yt2mp3.py --playlist "https://youtube.com/watch?v=...&list=RD..."
python C:\AI\mp3\yt2mp3.py "https://open.spotify.com/track/..."
```

## Budowanie samodzielnego .exe (tylko Windows)

```powershell
pip install pyinstaller
pyinstaller C:\AI\mp3\yt2mp3_gui.spec
```
Wynik: `dist\yt2mp3_gui.exe`

## Jak działa podział i źródła

| Źródło | Zachowanie |
|--------|------------|
| Playlista YouTube (`list=PL...`) | `NN - Tytuł.mp3` na utwór w `<nazwa_playlisty>/` |
| YouTube Mix (`list=RD...` + `v=`) | Domyślnie tylko 1 utwór; cały Mix z `--playlist` |
| Pojedynczy film + rozdziały | Jedno MP3 na rozdział w `<tytuł_filmu>/` |
| Pojedynczy film + timestampy w opisie | Jedno MP3 na segment w `<tytuł_filmu>/`; plik tymczasowy czyszczony |
| Pojedynczy film, nic innego | Jedno MP3 w folderze głównym |
| Utwór Spotify (bez `spotdl`) | Metadane ze Spotify, audio pobierane przez `ytsearch1:` |
| Utwór/album/playlista Spotify (ze `spotdl`) | Pobieranie i tagowanie przez `spotdl` |

Całe audio z YouTube kodowane jest przez `libmp3lame -q:a 0` (najwyższa jakość VBR).

## Licencja

Użytek osobisty. `yt-dlp`, `ffmpeg` i `spotdl` zachowują swoje własne licencje.

## Testy

Testy jednostkowe znajdują się w `tests/unit_tests.py` (42 testy) i pokrywają:

- `time_to_seconds` — parsowanie MM:SS i HH:MM:SS
- `safe_name` — znaki niedozwolone w Windows, obcinanie, pusty/None
- `parse_description_timestamps` — timestampy na początku i końcu linii, mieszane separatory, sortowanie, pusty opis
- `is_youtube_mix_with_video` — wykrywanie YouTube Mix (`list=RD...`) vs zwykłe playlisty i pojedyncze filmy
- `handle_single_video` i `handle_playlist` — pojedynczy film, rozdziały, timestampy w opisie i playlista z zamockowanym `yt-dlp`/`ffmpeg`
- `cut_with_ffmpeg` — weryfikacja wywołania `ffmpeg` raz na segment
- Obsługa Spotify — rozpoznawanie URL/zasobów, parsowanie HTML, preferowanie `spotdl` i fallback `ytsearch1:`
- Wbudowany backend i zatrzymywanie — `run_download` z `cancel_event`, przerywanie w `progress_hook` / `postprocessor_hook` (`DownloadCancelled`), `_GuiLogStream` oraz `get_app_dir` w trybie `.exe`
- Helpery GUI — parsowanie linii postępu oraz `[item] X/Y`, budowanie komendy CLI, odczyt/zapis konfiguracji i kolorowanie logów

Uruchomienie bez dostępu do sieci (`yt-dlp` jest zastępowane atrapą):

```powershell
python -m unittest tests.unit_tests -v
```

## Wyjście postępu

Podczas pobierania `yt-dlp` wypisuje postęp na standardowe wyjście (przechwytywany i parsowany przez pasek postępu GUI):

```
[download]  45.2% of 12.34MiB at 1.23MiB/s ETA 00:15  video.mp4
[download] Zakończono pobieranie: video.mp4
```

Aktualizacje są ograniczane (min. 1% zmiany lub 1 sekunda), aby log nie był zalewany.
