# yt2mp3 — konwerter audio/wideo z dowolnego serwisu (yt-dlp)

Narzędzie desktopowe do pobierania dźwięku i wideo z **dowolnego serwisu obsługiwanego przez yt-dlp** (YouTube, Spotify, Twitch, Kick, Vimeo, Facebook, Instagram i setki innych) i zapisywania jako wysokiej jakości MP3 (VBR, `-q:a 0`).

## Funkcje

- **Dowolny serwis yt-dlp** — wklej URL z YouTube, Spotify, Twitch, Kick, Vimeo, Facebook, Instagram, SoundCloud itp. yt-dlp obsługuje wyciąganie natywnie.
- **Pojedynczy film/utwór** → jeden plik MP3/MP4
- **Playlista YouTube** → każdy utwór jako osobny MP3 z nazwą `NN - Tytuł.mp3` w podfolderze playlisty (szybkie wykrywanie przez `extract_flat`). Równoległe pobieranie jest wspierane przez checkbox **"Użyj wątków dla playlisty"** (1–16 wątków) w GUI lub flagę `--workers N` w CLI (domyślnie `4`, dotyczy tylko playlist).
- **YouTube Mix (`list=RD...`)** → domyślnie pobiera tylko wskazany utwór (użyj `--playlist`, aby pobrać cały Mix)
- **Film z rozdziałami YouTube** → podział na osobne MP3 per rozdział przez `yt-dlp --split-chapters`
- **Film bez rozdziałów, ale z timestampami w opisie** → parsowanie `MM:SS` / `HH:MM:SS` z opisu, pobranie pełnego audio do folderu tymczasowego, a następnie cięcie przez `ffmpeg` na osobne MP3 z metadanymi (tytuł, numer ścieżki); plik tymczasowy jest usuwany
- **Brak rozdziałów i timestampów** → fallback do pojedynczego pliku MP3
- **Okładka (miniaturka) w tagach ID3** — miniaturka z serwisu jest pobierana i osadzana w MP3 przez ffmpeg (`--embed-thumbnail` włączone domyślnie, `--no-thumbnail` wyłącza)
- **Normalizacja głośności (loudnorm)** — opcjonalny filtr ffmpeg (-16 LUFS / LRA 11 / TP -1.5) przez flagę `--normalize`
- **Pełne metadane ID3 / MP4** — artysta, album, gatunek, rok, komentarz, kompozytor, numer utworu osadzane przez ffmpeg (`--artist`, `--album`, `--genre`, `--year`, `--comment`; pola w GUI również dostępne). Metadane są **automatycznie wyciągane** z informacji yt-dlp i opisu filmu (wzorce typu `Artysta: ...`, `Album: ...`, `Gatunek: ...`, `Rok: ...`, `℗ 2024`), separatora w tytule (`Artysta - Tytuł`), nazwy kanału i daty uploadu. Wartości z CLI mają pierwszeństwo przed automatycznie wykrytymi.
- **Spotify (tryb hybrydowy)**:
  - Gdy zainstalowane jest `spotdl` (`pip install spotdl`), obsługuje pojedyncze utwory, albumy i playlisty przez `spotdl`
  - Bez `spotdl` pojedyncze utwory są rozpoznawane z metadanych Spotify i pobierane przez `yt-dlp` (`ytsearch1:Wykonawca - Tytuł`)
- **Transmisje na żywo (Twitch, Kick, YouTube LIVE, …)** → nagrywane przez ffmpeg do momentu kliknięcia Stop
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
├── yt2mp3/            # Backend pakiet (yt-dlp + ffmpeg + obsługa Spotify)
│   ├── __init__.py    # Główny punkt wejścia — orquestracja + re-eksporty publicznego API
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
python -m yt2mp3 --retag pobrane.mp3 --artist "Nowy Artysta" --album "Nowy Album"
```

## Budowanie samodzielnego .exe (tylko Windows)

```powershell
pip install pyinstaller
pyinstaller C:\AI\mp3\yt2mp3_gui.spec
```
Wynik: `dist\yt2mp3_gui.exe`

### Opcje GUI

- **Osadź okładkę (ID3)** — pobiera miniaturkę z YouTube i zapisuje ją w tagach ID3 MP3 (włączone domyślnie)
- **Normalizuj głośność (loudnorm)** — stosuje filtr ffmpeg `loudnorm=I=-16:LRA=11:TP=-1.5` dla jednolitego poziomu głośności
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

## Nowe funkcje

### Plik z wieloma URL-ami (`--urls-file`)
Przetwórz wiele URLi z pliku tekstowego (po jednym w linii):
```powershell
python -m yt2mp3 --urls-file urls.txt
```

### Detekcja duplikatów (`--skip-existing` / `--force`)
Pomiń pobieranie jeśli plik już istnieje. `--force` nadpisuje istniejące:
```powershell
python -m yt2mp3 --skip-existing "https://youtube.com/watch?v=..."
python -m yt2mp3 --skip-existing --force "https://youtube.com/watch?v=..."
```

### Ponowne tagowanie (`--retag`)
Nadaj/aktualizuj metadady w istniejącym pliku bez ponownego pobierania:
```powershell
python -m yt2mp3 --retag pobrane.mp3 --artist "Nowy Artysta" --album "Nowy Album"
```

### Proxy i User-Agent (`--proxy` / `--user-agent`)
```powershell
python -m yt2mp3 --proxy "http://127.0.0.1:8080" --user-agent "Mozilla/5.0 ..." "https://youtube.com/watch?v=..."
```

### Ciasteczka z przeglądarki (`--cookies-from-browser`)
Niektóre serwisy (np. Reddit) wymagają teraz uwierzytelnienia. Wczytaj ciasteczka z przeglądarki:
```powershell
python -m yt2mp3 --cookies-from-browser chrome "https://www.reddit.com/r/..."
```
Obsługiwane przeglądarki: `chrome`, `firefox`, `edge`, `safari`, `opera`, `brave`, `vivaldi`.
W GUI: zaznacz **Użyj ciasteczek z przeglądarki** i wybierz przeglądarkę z listy rozwijanej.

### Plik cookies (`--cookies`)
Jeśli odczyt ciasteczek z przeglądarki się nie powiedzie (np. przeglądarka jest otwarta/zablokowana), wyeksportuj ciasteczka do pliku `cookies.txt` (np. rozszerzeniem "Get cookies.txt LOCALLY") i podaj ścieżkę:
```powershell
python -m yt2mp3 --cookies cookies.txt "https://www.reddit.com/r/..."
```
W GUI: zaznacz **Użyj ciasteczek z przeglądarki**, wpisz ścieżkę do `cookies.txt` lub kliknij **Przeglądaj…**.

### Historia pobrań (`downloads.json`)
Każde pobranie jest zapisywane w `downloads.json` obok domyślnego folderu wyjściowego. W GUI dostępna jest zakładka „Historia” z podglądem i eksportem CSV.

## Licencja

Użytek osobisty. `yt-dlp`, `ffmpeg` i `spotdl` zachowują swoje własne licencje.

## Testy

Testy jednostkowe znajdują się w `tests/unit_tests.py` (**115 testy**) i pokrywają:

- `time_to_seconds` — parsowanie MM:SS i HH:MM:SS
- `safe_name` — znaki niedozwolone w Windows, obcinanie, pusty/None
- `parse_description_timestamps` — timestampy na początku i końcu linii, mieszane separatory, sortowanie, pusty opis
- `is_youtube_mix_with_video` — wykrywanie YouTube Mix (`list=RD...`) vs zwykłe playlisty i pojedyncze filmy
- `handle_single_video` i `handle_playlist` — pojedynczy film, rozdziały, timestampy w opisie i playlista z zamockowanym `yt-dlp`/`ffmpeg`
- `cut_with_ffmpeg` — weryfikacja wywołania `ffmpeg` raz na segment
- Obsługa Spotify — rozpoznawanie URL/zasobów, parsowanie HTML, preferowanie `spotdl` i fallback `ytsearch1:`
- Wbudowany backend i zatrzymywanie — `run_download` z `cancel_event`, przerywanie w `progress_hook` / `postprocessor_hook` (`DownloadCancelled`), `_GuiLogStream` oraz `get_app_dir` w trybie `.exe`
- Helpery GUI — parsowanie linii postępu oraz `[item] X/Y`, budowanie komendy CLI, odczyt/zapis konfiguracji i kolorowanie logów
- `progress_hook` — `eta` jako `float` nie wyrzuca `ValueError: Unknown format code 'd'`
- `_build_ydl_opts` — brak klucza `extract_flat` (zapobiegał błędom Reddit API 403 w `extract_info`)
- Priorytet ciasteczek w GUI — `cookiefile` (`Y:/cookies.txt`) wygrywa z przeglądarką; fallback do przeglądarki gdy plik brakuje

Testy prywatności i bezpieczeństwa znajdują się w `tests/test_privacy.py` (**18 testy**) i pokrywają:

- `noupdate = True` — zablokowana automatyczna aktualizacja yt-dlp
- Sanitizacja logów ciasteczek — w logach tylko nazwa pliku, nigdy pełna ścieżka
- Sanitizacja komunikatów błędów — zapytania w URL (np. `?token=secret`) są usuwane z logów
- Walidacja URL — zablokowane schematy `file://`, `ftp://`, `javascript:`, `data:`, `about:`, `chrome://`, `edge://`; dozwolone tylko `http`/`https`

Testy bezpieczeństwa znajdują się w `tests/test_security.py` (**34 testy**) i pokrywają:

- SSRF: blokada localhost / prywatnych / link-local / multicast / niepublicznych IP (SEC-01, SEC-02)
- Walidacja schematu URL: tylko `http`/`https`, blokada `http://` / `file://` / `data://` itp. (SEC-01, SEC-02)
- Blokada przekierowań: brak auto-follow przy pobieraniu miniaturki (SEC-01, SEC-02)
- Limity rozmiaru: limit strumienia miniaturki (SEC-01)
- Walidacja URL manifestu i segmentów w nagrywaniu na żywo Twitch (SEC-02)
- Przejście po ścieżce / symlink: bezpieczne pliki tymczasowe przez `mkstemp` + atomowe `os.replace` (SEC-03)
- Redakcja sekretów: maskowanie `cookiefile` w logach `ydl_opts`, usuwanie zapytań z URL (SEC-04, SEC-05)

Uruchomienie bez dostępu do sieci (`yt-dlp` jest zastępowane atrapą):

```powershell
python -m unittest tests.unit_tests tests.test_privacy tests.test_security -v
```

## Budowanie samodzielnego `.exe`

Stworzenie pojedynczego pliku wykonywalnego bez okna konsoli przez PyInstaller:

```powershell
# Git Bash / MSYS:
./build_exe.sh

# PowerShell / cmd:
build_exe.bat

# Ręcznie (dowolna powłoka):
$PY = "C:\Users\sirda\.hermes\tools\python-3.14.9+20261021-win32-x64\python.exe"
& $PY -m PyInstaller --noconfirm --clean --onefile --windowed --paths C:\AI\mp3 yt2mp3_gui.py
```

Powstały `.exe` znajduje się w `C:/AI/mp3/dist/yt2mp3_gui.exe` i pamięta `output_folder` oraz `playlist_mode` w `yt2mp3_config.json` obok siebie.

## Wyjście postępu

Podczas pobierania `yt-dlp` wypisuje postęp na standardowe wyjście (przechwytywany i parsowany przez pasek postępu GUI):

```
[download]  45.2% of 12.34MiB at 1.23MiB/s ETA 00:15  video.mp4
[download] Zakończono pobieranie: video.mp4
```

Aktualizacje są ograniczane (min. 1% zmiany lub 1 sekunda), aby log nie był zalewany.

## Prywatność i bezpieczeństwo (fakty z kodu)

### Brak telemetrii
Aplikacja nie wysyła żadnych danych o użytkowniku, informacji o urządzeniu ani historii pobrań na zewnętrzne serwery. W kodzie nie ma modułów analitycznych, reporterów awarii ani identyfikatorów instalacji.

### Sieć
- Ruch sieciowy występuje tylko podczas pobierania mediów przez `yt-dlp` oraz podczas pobierania metadanych ze Spotify (strona utworu) lub strumieni HLS Twitcha.
- Aplikacja nie wykonuje auto-update `yt-dlp` ani `spotdl` (`noupdate = True` w opcjach yt-dlp). Wersje zależności są zablokowane w pliku `requirements.lock`.
- Opcjonalny plik `cookies.txt` oraz ciasteczka z przeglądarki są przekazywane bezpośrednio do `yt-dlp`/`spotdl` jako argumenty procesu. Nie są wysyłane nigdzie indziej.
- Bezpieczeństwo sieci: zablokowane schematy `file://`, `ftp://`, `javascript:`, `data:` i inne niebezpieczne; dozwolone tylko `http`/`https`. Zablokowane adresy IP prywatne / pętli zwrotnej / link-local / multicast. Przekierowania nie są automatycznie podążane.

### Logi
- Dziennik aplikacji może zawierać nazwę pliku ciasteczek (np. `cookies.txt`), nigdy pełnej ścieżki — tylko jeśli obsługa ciasteczek jest włączona. Zawartość pliku cookies nigdy nie jest logowana.
- Komunikaty błędów mogą zawierać adres URL źródłowy. Nie udostępniaj dziennika aplikacji osobom trzecim, jeśli zawiera on wrażliwe adresy.
- Zapytania w URL (np. `?token=secret`) są usuwane z logów i komunikatów błędów.

### Pliki lokalne
- Historia pobrań (`downloads.json`) jest przechowywana lokalnie w katalogu danych aplikacji. Nie jest wysyłana poza urządzenie.
- Tymczasowe pliki pobierania i okładek zapisywane są w katalogu tymczasowym systemu (unikalne nazwy przez `mkstemp`) i usuwane po zakończeniu. Pliki tymczasowe są atomowo przenoszone do miejsca docelowego przez `os.replace` po sprawdzeniu, że cel nie jest symlinkiem.

### Hartowanie bezpieczeństwa (SEC-01 .. SEC-08)
- **SEC-01**: `download_thumbnail()` wymaga `https://`, blokuje adresy IP prywatnych, brak przekierowań, limit 2 MB strumienia.
- **SEC-02**: `record_twitch_live_no_ads()` waliduje schemat/host/IP adresu manifestu, waliduje każdy adres URL segmentu po `urljoin()`, limity rozmiaru manifestu i segmentów, brak przekierowań.
- **SEC-03**: Bezpieczne pliki tymczasowe przez `mkstemp` + `O_EXCL`, odrzucanie symlinków, atomowe `os.replace`, sprzątanie w `finally`.
- **SEC-04**: Centralna funkcja `sanitize_url()` używana w historii pobrań, logach GUI i eksporcie CSV. `redact_error_message()` usuwa tokeny/identyfikatory sesji z komunikatów błędów.
- **SEC-05**: `cookiefile` maskowane w logach `ydl_opts` (tylko nazwa pliku / `<brak>`).
- **SEC-06**: `find_ffmpeg()` nie skanuje już katalogu agenta Hermes; nadpisanie przez `YT2MP3_FFMPEG`; konfiguracja budowania używa ścieżek względnych.
- **SEC-07**: `requirements.lock` z zablokowanymi wersjami (`yt-dlp==2026.12.12`, `browser-cookie3==0.20.1`, `pycryptodomex==3.24.2`).
- **SEC-08**: `tests/test_security.py` (34 testy) couvrant blokadę SSRF, blokadę przekierowań, walidację miniaturki, redakcję sekretów, bezpieczne pliki tymczasowe, odrzucanie symlinków. `pip-audit` + SBOM w CI.

## Języki

GUI obsługuje **English (🇺🇸)**, **Español (🇪🇸)** i **Polski (🇵🇱)**. Kliknij przycisk języka w prawym górnym rogu paska akcji, aby przełączać między nimi; wybór jest zapisywany w `yt2mp3_config.json` i przywracany przy następnym uruchomieniu.
