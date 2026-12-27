# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller specification for building LrcMan as a single-file GUI executable."""

import os
from pathlib import Path
import re


def _resolve_app_version() -> str:
    env_ver = os.environ.get("LRCMAN_VERSION", "").strip()
    if env_ver:
        return env_ver.lstrip("vV")
    init_file = Path("src/lrcman/__init__.py")
    match = re.search(
        r'__version__\s*=\s*["\']([^"\']+)["\']',
        init_file.read_text(encoding="utf-8"),
    )
    if not match:
        raise RuntimeError("Could not locate __version__ in src/lrcman/__init__.py")
    return match.group(1)


APP_VERSION = _resolve_app_version()
EXE_NAME = f"LrcMan-v{APP_VERSION}"

a = Analysis(
    ["src/lrcman/__main__.py"],
    pathex=["src"],
    binaries=[],
    datas=[
        ("src/lrcman/resources", "lrcman/resources"),
    ],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        # Exclude unused heavy Qt modules to keep the single-file executable lean.
        "PySide6.QtWebEngineCore",
        "PySide6.QtWebEngineWidgets",
        "PySide6.QtWebEngineQuick",
        "PySide6.QtWebChannel",
        "PySide6.QtPdf",
        "PySide6.QtPdfWidgets",
        "PySide6.Qt3DCore",
        "PySide6.Qt3DRender",
        "PySide6.Qt3DInput",
        "PySide6.Qt3DLogic",
        "PySide6.Qt3DExtras",
        "PySide6.Qt3DAnimation",
        "PySide6.QtQuick",
        "PySide6.QtQuickWidgets",
        "PySide6.QtQuick3D",
        "PySide6.QtQml",
        "PySide6.QtCharts",
        "PySide6.QtDataVisualization",
        "PySide6.QtGraphs",
        "PySide6.QtDesigner",
        "PySide6.QtHelp",
        "PySide6.QtSql",
        "PySide6.QtTest",
        # Exclude test tooling.
        "pytest",
        "pytestqt",
    ],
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
    name=EXE_NAME,
    icon="src/lrcman/resources/icons/lrcman.ico",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
