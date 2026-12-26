# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for the single-file OmniTrader.exe desktop application.

Build from the repository root (or via scripts\\build_exe.ps1):

    backend\\.venv\\Scripts\\python.exe -m PyInstaller --noconfirm --clean ^
        --distpath release --workpath build\\pyinstaller backend\\OmniTrader.spec
"""
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

ROOT = Path(SPECPATH).resolve().parent
BACKEND = ROOT / "backend"
FRONTEND_DIST = ROOT / "frontend" / "dist"

if not (FRONTEND_DIST / "index.html").exists():
    raise SystemExit(
        "frontend/dist/index.html is missing. Run `npm run build` in frontend/ first."
    )

hiddenimports = (
    collect_submodules("app")
    + collect_submodules("uvicorn")
    + collect_submodules("sqlalchemy.dialects")
    + collect_submodules("jose")
    + collect_submodules("passlib")
    + collect_submodules("asyncpg")
    # CCXT loads exchange classes dynamically by name; include the async
    # exchanges and their base/abstract modules used by the crypto fallback.
    + collect_submodules("ccxt.async_support")
    + collect_submodules("ccxt.base")
    + collect_submodules("ccxt.abstract")
    + [
        "aiosqlite",
        "greenlet",
        "bcrypt",
        "orjson",
        "h11",
        "websockets",
        "httpx",
        "httpcore",
        "anyio",
        "sniffio",
        "certifi",
        "structlog",
        "prometheus_client",
        "email_validator",
        "multipart",
        "python_multipart",
        "dateutil",
        "csv",
        "sqlite3",
        "ssl",
        "secrets",
        "uuid",
    ]
)

a = Analysis(
    [str(BACKEND / "desktop_entry.py")],
    pathex=[str(BACKEND)],
    binaries=[],
    datas=[(str(FRONTEND_DIST), "frontend/dist")],
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "tkinter",
        "pytest",
        "IPython",
        "notebook",
        "matplotlib",
        "PyQt5",
        "PySide6",
        "PySide2",
        "wx",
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
    name="OmniTrader",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
