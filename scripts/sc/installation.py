"""Check the private runtime without importing any of its video dependencies."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

from . import ffmpeg_tools, providers
from .paths import MODELS, VENV_PY

SETUP = Path(__file__).resolve().parents[1] / "setup_env.py"
PACKAGES = {
    "faster_whisper": "faster-whisper", "cv2": "opencv-python-headless",
    "PIL": "pillow", "numpy": "numpy", "yt_dlp": "yt-dlp[default]",
    "rich": "rich>=13.7", "readchar": "readchar>=4.1",
}
AI_PACKAGES = {"codex": "@openai/codex", "claude": "@anthropic-ai/claude-code",
               "opencode": "opencode-ai"}
AI_CHOICES = ("codex", "claude", "agy", "opencode")
AI_LOGIN = {
    "agy": "Run 'agy login' in a terminal to sign in, then restart Kinetiq.",
    "claude": "Run 'claude' in a terminal (and /login) to sign in, then restart Kinetiq.",
    "codex": "Run 'codex' in a terminal to sign in, then restart Kinetiq.",
    "opencode": "Run 'opencode' in a terminal to sign in, then restart Kinetiq.",
}


def missing_packages():
    if not VENV_PY.is_file():
        return list(PACKAGES)
    # One isolated process, without loading Whisper or starting a model download.
    code = ("import importlib.util, sys; "
            "print(' '.join(m for m in sys.argv[1:] if importlib.util.find_spec(m) is None))")
    try:
        result = subprocess.run([str(VENV_PY), "-I", "-c", code, *PACKAGES],
                                capture_output=True, text=True, timeout=10, check=True)
    except (OSError, subprocess.SubprocessError):
        return list(PACKAGES)
    missing = [m for m in PACKAGES if m in result.stdout.split()]
    if "yt_dlp" not in missing and not shutil.which("yt-dlp", path=str(VENV_PY.parent)):
        missing.append("yt_dlp")
    return missing


def model_ready(name):
    repo = MODELS / "whisper" / f"models--Systran--faster-whisper-{name}"
    try:
        revision = (repo / "refs" / "main").read_text().strip()
        snapshot = repo / "snapshots" / revision
        return ((snapshot / "model.bin").stat().st_size > 1_000_000 and
                all((snapshot / file).stat().st_size > 0 for file in ("config.json", "tokenizer.json")))
    except (OSError, UnicodeError):
        return False


def inspect_install(*, repair_ffmpeg=False):
    issues = {}
    issue = ffmpeg_tools.check(repair=repair_ffmpeg)
    if issue:
        issues["ffmpeg"] = issue
    if not any(shutil.which(tool) for tool in ("node", "deno", "bun")):
        issues["node"] = "JavaScript runtime for YouTube (Node.js, Deno or Bun)"
    packages = missing_packages()
    if packages:
        issues["packages"] = ("Private Python environment" if not VENV_PY.is_file() else
                              "Python packages: " + ", ".join(PACKAGES[m] for m in packages))
    models = [name for name in ("tiny", "base") if not model_ready(name)]
    if models:
        issues["models"] = "Whisper models: " + ", ".join(models)
    if not providers.installed():
        issues["ai"] = "AI command-line tool for ranking clips"
    return issues


def install_system(tool):
    if tool == "ffmpeg" and ffmpeg_tools.IS_MAC:
        issue = ffmpeg_tools.check(repair=True)
        if issue:
            raise OSError(issue)
        return
    package = {"ffmpeg": "Gyan.FFmpeg", "node": "OpenJS.NodeJS.LTS"}[tool]
    if os.name == "nt" and shutil.which("winget"):
        cmd = ["winget", "install", "--id", package, "--exact", "--source", "winget"]
    elif shutil.which("brew"):
        cmd = ["brew", "install", tool]
    else:
        hint = (f"winget install {package}" if os.name == "nt" else
                f"brew install {tool}" if sys.platform == "darwin" else
                "Install FFmpeg and Node.js with your system package manager.")
        print(f"  Manual installation needed. {hint}")
        return
    subprocess.run(cmd, check=True)
    if os.name == "nt":
        # Pick up common new installation paths without replacing the user's PATH.
        extra = [Path.home() / "AppData/Local/Microsoft/WinGet/Links",
                 Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "nodejs"]
        os.environ["PATH"] += os.pathsep + os.pathsep.join(str(p) for p in extra if p.is_dir())


def _install_ai(name, issues):
    from . import terminal as ui

    if name == "agy":
        if os.name == "nt":
            cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                   "-Command", "irm https://antigravity.google/cli/install.ps1 | iex"]
        else:
            cmd = ["bash", "-c", "curl -fsSL https://antigravity.google/cli/install.sh | bash"]
        subprocess.run(cmd, check=True)
    else:
        if not shutil.which("npm") and "node" not in issues:
            install_system("node")
        npm = shutil.which("npm")
        if not npm:
            ui.console.print("  Install Node.js with npm and restart your terminal.", style=ui.GOLD)
            return False
        subprocess.run([npm, "install", "-g", AI_PACKAGES[name]], check=True)
    ui.console.print(f"  Installed {providers.NAMES[name]}. {AI_LOGIN[name]}", style=ui.GOLD)
    return True


def repair(issues):
    from . import terminal as ui

    for tool in ("ffmpeg", "node"):
        if tool in issues:
            install_system(tool)
    if "packages" in issues or "models" in issues:
        subprocess.run([sys.executable, str(SETUP), "--repair"], check=True)
    if "ai" in issues and not providers.installed():
        rows = [(str(i), providers.NAMES[name], "Official installation")
                for i, name in enumerate(AI_CHOICES, 1)]
        ui.console.print("  Choose an AI CLI to install:")
        choice = ui.choose("Install AI tool", rows + [("q", "Skip", "")])
        if choice == "q":
            return False
        name = AI_CHOICES[int(choice) - 1]
        if _install_ai(name, issues):
            return "restart"
    return None


def ensure(*, startup):
    from . import terminal as ui

    auto_repair = True
    while True:
        issues = inspect_install(repair_ffmpeg=auto_repair)
        auto_repair = False  # Subsequent attempts require choosing Repair.
        if not issues:
            if startup:
                ui.console.print("  ✓  Installation ready\n", style=ui.MINT)
            return True
        ui.console.print("  Installation needs attention", style="bold " + ui.GOLD)
        for message in issues.values():
            ui.console.print(f"  •  {message}", style=ui.GOLD)
        choices = [("1", "Repair", "Install missing items"), ("2", "Check again", "")]
        if startup and set(issues) == {"ai"}:
            choices.append(("3", "Continue without AI", "Search only"))
        choices.append(("q", "Quit" if startup else "Back", ""))
        choice = ui.choose("Check & repair", choices)
        if choice == "q":
            return False
        if choice == "3":
            return True
        if choice == "1":
            try:
                if repair(issues) == "restart":
                    return False
            except (OSError, subprocess.SubprocessError) as exc:
                ui.console.print(f"  Repair failed: {exc}", style=ui.RED)
            ui.console.print("  Checking again. If PATH changed, reopen your terminal.", style=ui.BLUE)
