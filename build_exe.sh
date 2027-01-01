#!/usr/bin/env bash
# Skrót budowania .exe przez PyInstaller (uruchamiać z git-bash/MSYS).
set -euo pipefail

PY="${PY:-C:/Users/sirda/.hermes/tools/python-3.14.9+20261021-win32-x64/python.exe}"
PROJECT_DIR="C:/AI/mp3"

cd "$PROJECT_DIR"
"$PY" -m PyInstaller --noconfirm --clean --onefile --windowed --paths "$PROJECT_DIR" yt2mp3_gui.py
