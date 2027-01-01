# -*- mode: python ; coding: utf-8 -*-

import os
import sys

# Resolve project dir relative to this .spec file (no hardcoded C:\AI\mp3)
PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))

a = Analysis(
    [os.path.join(PROJECT_DIR, "yt2mp3_gui.py")],
    pathex=[PROJECT_DIR],
    binaries=[],
    datas=[(os.path.join(PROJECT_DIR, "translations.json"), ".")],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="yt2mp3_gui",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
