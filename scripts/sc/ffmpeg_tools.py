"""FFmpeg checks shared by setup, the launcher and the private runtime."""

import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path

IS_MAC = sys.platform == "darwin"
MAC_FIX = "Run brew install ffmpeg-full, then kinetiq doctor."
_lock = threading.Lock()


def _supports_ass(binary):
    result = subprocess.run([binary, "-hide_banner", "-filters"], capture_output=True,
                            text=True, errors="replace", timeout=10, check=True)
    # The number of flag columns varies between FFmpeg releases.
    return any(line.split()[1:3] == ["ass", "V->V"] for line in result.stdout.splitlines())


def _use_full(brew):
    # ffmpeg-full is keg-only. Use Homebrew's actual prefix, including on Intel Macs.
    try:
        prefix = subprocess.run([brew, "--prefix", "ffmpeg-full"], capture_output=True,
                                text=True, timeout=15, check=True).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return False
    if not Path(prefix).is_absolute():
        return False
    folder = str(Path(prefix) / "bin")
    binary = shutil.which("ffmpeg", path=folder)
    try:
        if not binary or not shutil.which("ffprobe", path=folder) or not _supports_ass(binary):
            return False
    except (OSError, subprocess.SubprocessError):
        return False
    os.environ["PATH"] = folder + os.pathsep + os.environ.get("PATH", "")
    return True


def check(*, repair=False):
    """Prefer working tools on PATH. Only install on macOS in repair mode."""
    with _lock:
        binary = shutil.which("ffmpeg")
        if not binary:
            issue = "ffmpeg not found"
        elif not shutil.which("ffprobe"):
            issue = "ffprobe not found"
        else:
            try:
                if _supports_ass(binary):
                    return None
            except (OSError, subprocess.SubprocessError) as exc:
                return f"Cannot check FFmpeg filters: {exc}"
            issue = "FFmpeg is missing the ass caption filter (libass)"
        if not IS_MAC:
            return issue
        brew = shutil.which("brew")
        if not brew:
            return f"{issue}. Install Homebrew or put brew on PATH. {MAC_FIX}"
        if _use_full(brew):
            return None
        if not repair:
            return f"{issue}. {MAC_FIX}"
        print(f"  {issue}. Installing ffmpeg-full with Homebrew...", flush=True)
        try:
            subprocess.run([brew, "install", "ffmpeg-full"], check=True, timeout=1800)
        except (OSError, subprocess.SubprocessError) as exc:
            return f"{issue}. Homebrew failed: {exc}. {MAC_FIX}"
        if not _use_full(brew):
            return (f"{issue}. Could not verify ffmpeg-full after installation. "
                    "Try brew reinstall ffmpeg-full, then kinetiq doctor.")
        return None
