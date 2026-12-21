"""Build a native, double-clickable MovieDL app for the current OS with PyInstaller.

    pip install -e ".[build]"      (Linux: also ".[qt]" for a native window)
    python scripts/build.py

Output: dist/MovieDL/ (Windows/Linux) or dist/MovieDL.app (macOS).
The browser engine (Chromium) is downloaded automatically on first launch.
"""
import os
import sys
from pathlib import Path

import PyInstaller.__main__

root = Path(__file__).resolve().parent.parent
sep = os.pathsep
args = [
    str(root / "scripts" / "entry.py"),
    "--name", "MovieDL",
    "--noconfirm",
    "--windowed",
    "--add-data", f"{root / 'moviedl' / 'static'}{sep}moviedl/static",
    "--collect-all", "playwright",      # includes the Node driver Playwright needs
    "--collect-submodules", "yt_dlp",
    "--collect-submodules", "uvicorn",
    "--collect-all", "webview",
    "--paths", str(root),
]
icon = root / "assets" / ("icon.ico" if sys.platform == "win32" else "icon.icns")
if icon.exists():
    args += ["--icon", str(icon)]
PyInstaller.__main__.run(args + sys.argv[1:])  # e.g. --distpath, --onefile
