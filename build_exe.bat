@echo off
setlocal

set "PY=C:\Users\sirda\.hermes\tools\python-3.14.9+20261021-win32-x64\python.exe"
cd /d "C:\AI\mp3"

"%PY%" -m PyInstaller --noconfirm --clean --onefile --windowed --paths C:\AI\mp3 yt2mp3_gui.py
