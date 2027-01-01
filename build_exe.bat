@echo off
setlocal

set "PY=C:\Users\sirda\.hermes\tools\python-3.14.9+20261021-win32-x64\python.exe"
cd /d "C:\AI\mp3"

"%PY%" -m PyInstaller --noconfirm --clean --onedir --console --paths C:/AI/mp3 --version-file "version_info.txt" --add-data "translations.json;." yt2mp3_gui.py
