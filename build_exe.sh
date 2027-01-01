#!/usr/bin/env bash
# Skrót budowania .exe przez PyInstaller (uruchamiać z git-bash/MSYS).
set -euo pipefail

PY="${PY:-python3}"
PROJECT_DIR="${PROJECT_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)}"

cd "$PROJECT_DIR"

"$PY" -m PyInstaller --noconfirm --clean --onedir --console --paths "$PROJECT_DIR" --version-file "version_info.txt" --add-data "translations.json;." yt2mp3_gui.py
