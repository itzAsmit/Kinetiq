"""Paths shared by setup and the CLI, before third-party packages are installed."""

import os
import re
from itertools import count
from pathlib import Path


def downloads():
    if os.name == "nt":
        import winreg
        folders = r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, folders) as key:
                value, _ = winreg.QueryValueEx(key, "{374DE290-123F-4565-9164-39C4925E467B}")
                path = Path(os.path.expandvars(value))
                if path.is_absolute():
                    return path
        except OSError:
            pass
    return Path.home() / "Downloads"


def preferred_directory(parent, name, *legacy):
    """Use existing installations in place, including non-relocatable virtual environments."""
    return next((parent / item for item in (name, *legacy) if (parent / item).is_dir()),
                parent / name)


_home = (os.environ.get("KINETIQ_HOME") or os.environ.get("FRAMENEXUS_HOME")
         or os.environ.get("CLIPKIT_HOME"))
DATA = Path(_home) if _home else preferred_directory(Path.home(), "Kinetiq", "FrameNexus", "ClipKit")
OUTPUT = DATA if _home else downloads() / "Kinetiq Outputs"
ENV_DIR = preferred_directory(Path.home(), ".kinetiq", ".framenexus", ".clipkit")
VENV = ENV_DIR / "venv"
VENV_PY = VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
MODELS = ENV_DIR / "models"


def video_folder(root, title):
    """Reserve a single, Windows-safe directory without overwriting earlier exports."""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", title or "").strip()
    name = name[:100].rstrip(" .") or "Video"
    if re.fullmatch(r"CON|PRN|AUX|NUL|(?:COM|LPT)[1-9¹²³]", name.split(".")[0].rstrip(), re.I):
        name = "_" + name
    root.mkdir(parents=True, exist_ok=True)
    for index in count(1):
        folder = root / (name if index == 1 else f"{name} ({index})")
        try:
            folder.mkdir()
            return folder
        except FileExistsError:
            continue
