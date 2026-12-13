"""Local AI CLI discovery and preference, available before video setup."""

import shutil

from .paths import DATA

NAMES = {"gemini": "Gemini", "claude": "Claude", "codex": "Codex", "opencode": "OpenCode"}
PREFERENCE = DATA / "provider.txt"


def installed():
    return [name for name in NAMES if shutil.which(name)]


def saved():
    try:
        name = PREFERENCE.read_text(encoding="utf-8").strip().lower()
    except (OSError, UnicodeError):
        return None
    return name if name in NAMES else None


def save(name):
    if name not in NAMES:
        raise ValueError("Unknown AI provider")
    PREFERENCE.parent.mkdir(parents=True, exist_ok=True)
    PREFERENCE.write_text(name + "\n", encoding="utf-8")
