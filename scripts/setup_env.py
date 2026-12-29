#!/usr/bin/env python3
"""One-time setup for Kinetiq. Uses only the Python standard library, so it runs
before anything is installed. Safe to run again. Ends with the word READY.

    macOS:    python3 scripts/setup_env.py
    Windows:  python  scripts\\setup_env.py
"""

import os
import shutil
import subprocess
import sys
import urllib.request
from io import TextIOWrapper
from pathlib import Path

from sc import ffmpeg_tools
from sc.installation import PACKAGES, missing_packages, model_ready
from sc.paths import DATA, OUTPUT, ENV_DIR, VENV, VENV_PY, MODELS
from sc.providers import installed

IS_WIN = os.name == "nt"
IS_MAC = sys.platform == "darwin"
HERE = Path(__file__).resolve().parent

FACE_MODEL_URL = ("https://github.com/opencv/opencv_zoo/raw/main/models/"
                  "face_detection_yunet/face_detection_yunet_2023mar.onnx")

if isinstance(sys.stdout, TextIOWrapper):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def good(msg):
    print(f"  [ok]   {msg}", flush=True)


def bad(msg, fix):
    print(f"  [MISSING] {msg}\n          fix: {fix}", flush=True)


def hint(mac, win, linux):
    return mac if IS_MAC else win if IS_WIN else linux


def check_tools():
    missing = False
    print("Checking tools")
    if sys.version_info < (3, 9):
        bad(f"Python {sys.version.split()[0]} is too old (need 3.9+)",
            hint("brew install python@3.12", "winget install Python.Python.3.12", "install python3.12"))
        missing = True
    else:
        good(f"Python {sys.version.split()[0]}")
    issue = ffmpeg_tools.check(repair=True)
    if issue:
        bad(issue, hint("Check Homebrew and retry setup.", "winget install Gyan.FFmpeg",
                        "Install ffmpeg with libass support."))
        missing = True
    else:
        good("ffmpeg with ass captions (libass) and ffprobe")
    if shutil.which("deno") or shutil.which("node") or shutil.which("bun"):
        good("JavaScript runtime (YouTube downloads need one)")
    else:
        bad("no deno or node (YouTube downloads need one)",
            hint("brew install deno", "winget install DenoLand.Deno", "curl -fsSL https://deno.land/install.sh | sh"))
        missing = True
    brains = installed()
    if brains:
        good("AI CLI for picking moments: " + ", ".join(brains))
    else:
        print("  [note] no agy/claude/codex/opencode CLI found: moments will be picked by the "
              "agent itself (--brain agent)")
    free = shutil.disk_usage(Path.home()).free / 1e9
    if free < 3:
        bad(f"only {free:.1f} GB free", "free up space: setup needs ~1 GB, clipping ~0.15 GB per stream hour")
        missing = True
    else:
        good(f"disk: {free:.0f} GB free")
    return not missing


def make_venv():
    ENV_DIR.mkdir(parents=True, exist_ok=True)
    if VENV_PY.exists():
        good("private Python env exists")
        return
    print(f"Creating a private Python environment in {ENV_DIR}...")
    uv = shutil.which("uv")
    if uv:
        for version in ("3.12", "3.11", None):
            cmd = [uv, "venv", "-q", str(VENV)] + (["--python", version] if version else [])
            if subprocess.run(cmd).returncode == 0 and VENV_PY.exists():
                break
    if not VENV_PY.exists():
        subprocess.run([sys.executable, "-m", "venv", str(VENV)], check=True)
    good("private Python env created")


def install_packages(repair=False):
    requested = missing_packages() if repair else list(PACKAGES)
    packages = [PACKAGES[name] for name in requested]
    if not packages:
        return
    print("Installing Python packages: " + ", ".join(packages), flush=True)
    uv = shutil.which("uv")
    if uv:
        cmd = [uv, "pip", "install", "-q", "--python", str(VENV_PY)]
        if repair:
            for spec in packages:
                cmd.extend(["--reinstall-package", spec.split("[")[0].split(">")[0]])
        else:
            cmd.append("-U")
        cmd.extend(packages)
    else:
        subprocess.run([str(VENV_PY), "-m", "ensurepip", "--upgrade"], check=True)
        cmd = [str(VENV_PY), "-m", "pip", "install", "-q",
               "--force-reinstall" if repair else "-U", *packages]
    subprocess.run(cmd, check=True)
    good("Python packages")


def download_models(repair=False):
    names = [name for name in ("tiny", "base") if not repair or not model_ready(name)]
    code = (
        "import sys\n"
        "from faster_whisper import WhisperModel\n"
        "for n in sys.argv[2:]:\n"
        "    WhisperModel(n, device='cpu', compute_type='int8', download_root=sys.argv[1])\n"
    )
    (MODELS / "whisper").mkdir(parents=True, exist_ok=True)
    if names:
        print("Downloading Whisper models: " + ", ".join(names), flush=True)
        subprocess.run([str(VENV_PY), "-c", code, str(MODELS / "whisper"), *names], check=True)
    good("Whisper models (tiny = scanning the stream, base = captions)")
    face = MODELS / "face_yunet.onnx"
    if not face.exists() or face.stat().st_size < 10000:
        try:
            urllib.request.urlretrieve(FACE_MODEL_URL, face)
        except Exception as exc:  # noqa: BLE001
            print(f"  [note] face model download failed ({exc}); a simpler face finder will be used")
    if face.exists() and face.stat().st_size > 10000:
        good("face finder (OpenCV YuNet)")


def make_data_dir():
    DATA.mkdir(parents=True, exist_ok=True)
    OUTPUT.mkdir(parents=True, exist_ok=True)
    watch = DATA / "watchlist.txt"
    if not watch.exists():
        shutil.copy(HERE / "watchlist.txt", watch)
    good(f"output folder: {OUTPUT}")
    good(f"watchlist: {watch}")


def main():
    repair = sys.argv[1:] == ["--repair"]
    print("Kinetiq setup\n")
    if not check_tools():
        print("\nInstall the MISSING items above, open a new terminal, and run setup again.")
        sys.exit(1)
    make_venv()
    install_packages(repair)
    download_models(repair)
    make_data_dir()
    launcher = HERE / "kinetiq.py"
    py = "python" if IS_WIN else "python3"
    print(f"\nREADY. Try:  {py} \"{launcher}\" find --topic \"GTA 6\"")


if __name__ == "__main__":
    main()
