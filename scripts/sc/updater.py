"""Check GitHub for new commits or releases and guide or apply updates."""

import importlib.metadata
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

from .paths import DATA

REPO = "itzAsmit/Kinetiq"
REPO_URL = f"https://github.com/{REPO}"
GIT_URL = f"git+{REPO_URL}.git"
GITHUB_SHA_URL = f"https://api.github.com/repos/{REPO}/commits/main"
GITHUB_PYPROJECT_URL = f"https://raw.githubusercontent.com/{REPO}/main/pyproject.toml"
CHECK_TTL = 6 * 3600
CACHE_FILE = DATA / "update.json"


def _parse_version(text):
    return tuple(int(n) for n in re.findall(r"\d+", text or ""))


def _dist_info_dir():
    site_dir = Path(__file__).resolve().parents[2]
    matches = sorted(site_dir.glob("kinetiq_cli-*.dist-info"))
    return matches[-1] if matches else None


def _package_version():
    pyproject = Path(__file__).resolve().parents[2] / "pyproject.toml"
    try:
        match = re.search(r'^version\s*=\s*["\']([^"\']+)["\']',
                          pyproject.read_text(encoding="utf-8"), re.M)
        if match:
            return match.group(1)
    except OSError:
        pass
    if dist := _dist_info_dir():
        try:
            match = re.search(r'^Version:\s*(\S+)', (dist / "METADATA").read_text(encoding="utf-8"), re.M)
            if match:
                return match.group(1)
        except OSError:
            pass
    try:
        return importlib.metadata.version("kinetiq-cli")
    except importlib.metadata.PackageNotFoundError:
        return None


def _direct_url():
    # A checkout's egg-info on sys.path can shadow the installed wheel.
    if dist := _dist_info_dir():
        try:
            return json.loads((dist / "direct_url.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
    try:
        raw = importlib.metadata.distribution("kinetiq-cli").read_text("direct_url.json")
        return json.loads(raw) if raw else None
    except (importlib.metadata.PackageNotFoundError, OSError, ValueError):
        pass
    return None


def _git_head(repo_dir):
    if not repo_dir or not (Path(repo_dir) / ".git").exists() or not shutil.which("git"):
        return None
    try:
        res = subprocess.run(["git", "-C", str(repo_dir), "rev-parse", "HEAD"],
                             capture_output=True, text=True, timeout=3, check=True)
        sha = res.stdout.strip().lower()
        return sha if re.fullmatch(r"[0-9a-f]{40}", sha) else None
    except (OSError, subprocess.SubprocessError):
        return None


def local_info():
    """Return local version, commit SHA (if available), install kind, and repo path."""
    version = _package_version()
    root = Path(__file__).resolve().parents[2]
    # Running directly from a cloned checkout (or editable install).
    if (root / ".git").exists() and (root / "pyproject.toml").is_file():
        return {"version": version, "commit": _git_head(root), "install_kind": "git", "repo_dir": root}
    direct = _direct_url()
    if isinstance(direct, dict):
        vcs = direct.get("vcs_info")
        if isinstance(vcs, dict) and vcs.get("commit_id"):
            return {"version": version, "commit": vcs["commit_id"].lower(),
                    "install_kind": "uv_git", "repo_dir": None}
        url = direct.get("url") or ""
        if url.startswith("file://") and "dir_info" in direct:
            local_path = Path(urllib.request.url2pathname(urlsplit(url).path))
            # The checkout may have moved on since uv built this copy.
            try:
                commit = Path(__file__).with_name("revision.txt").read_text(encoding="ascii").strip()
            except OSError:
                commit = None
            return {"version": version, "commit": commit, "install_kind": "uv_local", "repo_dir": local_path}
    return {"version": version, "commit": None, "install_kind": "zip", "repo_dir": None}


def _fetch_text(url, headers=None, timeout=3.0):
    req = urllib.request.Request(url, headers={"User-Agent": "kinetiq-cli", **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", "replace")


def remote_info(timeout=3.0, *, local_commit=None):
    """Fetch latest main commit SHA and pyproject.toml version from GitHub."""
    commit = version = None
    try:
        sha = _fetch_text(GITHUB_SHA_URL, {"Accept": "application/vnd.github.sha"}, timeout).strip().lower()
        if re.fullmatch(r"[0-9a-f]{40}", sha):
            commit = sha
            if commit == local_commit:
                return {"commit": commit, "version": None}
    except (OSError, urllib.error.URLError, ValueError):
        pass
    try:
        text = _fetch_text(GITHUB_PYPROJECT_URL, timeout=timeout)
        match = re.search(r'^version\s*=\s*["\']([^"\']+)["\']', text, re.M)
        if match:
            version = match.group(1)
    except (OSError, urllib.error.URLError, ValueError):
        pass
    if not commit and not version:
        return None
    return {"commit": commit, "version": version}


def update_command(local):
    kind = local.get("install_kind")
    repo_dir = local.get("repo_dir")
    if kind == "git":
        return "git pull --ff-only"
    if kind == "uv_git":
        return "uv tool upgrade kinetiq-cli"
    if kind == "uv_local":
        if repo_dir and (Path(repo_dir) / ".git").exists():
            return f'git -C "{repo_dir}" pull --ff-only; uv tool upgrade --reinstall-package kinetiq-cli kinetiq-cli'
        return f"uv tool install --force {GIT_URL}"
    return f"Download latest ZIP from {REPO_URL}"


def _read_cache():
    try:
        data = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, UnicodeError, ValueError):
        return None


def _write_cache(data):
    try:
        CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        CACHE_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except OSError:
        pass


def check(*, force=False, timeout=2.5):
    """Compare local installation against GitHub main. Returns None when offline/disabled."""
    if not force and os.environ.get("KINETIQ_NO_UPDATE_CHECK"):
        return None
    local = local_info()
    remote = None
    if not force:
        cached = _read_cache()
        if cached and time.time() - cached.get("_at", 0) < CHECK_TTL:
            remote = cached
    if remote is None:
        remote = remote_info(timeout=timeout, local_commit=local["commit"])
        if not remote:
            return None
        _write_cache({"_at": time.time(), **remote})
    available = False
    if local["commit"] and remote.get("commit"):
        available = local["commit"] != remote["commit"]
    elif local["version"] and remote.get("version"):
        available = _parse_version(remote["version"]) > _parse_version(local["version"])
    return {
        "available": available,
        "local_version": local["version"],
        "remote_version": remote.get("version"),
        "local_commit": local["commit"],
        "remote_commit": remote.get("commit"),
        "install_kind": local["install_kind"],
        "repo_dir": str(local["repo_dir"]) if local["repo_dir"] else None,
        "update_cmd": update_command(local),
    }


def check_on_launch():
    """Always fetch fresh data on launch unless the user explicitly opted out."""
    if os.environ.get("KINETIQ_NO_UPDATE_CHECK"):
        return None
    try:
        return check(force=True, timeout=2.5)
    except Exception:
        # A failed optional check must never prevent starting the CLI.
        return None


def run_update():
    """CLI handler for `kinetiq update`."""
    print("Checking GitHub for updates...")
    info = check(force=True, timeout=5.0)
    if not info:
        print("Could not reach GitHub. Check your internet connection and try again.", file=sys.stderr)
        return 1
    if not info["available"]:
        ver = f" v{info['local_version']}" if info["local_version"] else ""
        print(f"Kinetiq{ver} is up to date.")
        return 0
    if info["remote_version"] and info["remote_version"] != info["local_version"]:
        print(f"Update available: v{info['remote_version']} (installed: v{info['local_version'] or '?'})")
    else:
        print("A Kinetiq update is available.")
    return apply_update(info)


def _upgrade_after_exit(command):
    # uv can't replace the running Windows entry point. Only fixed uv
    # arguments go into PowerShell, never the user's checkout path.
    script = f"""
        Wait-Process -Id {os.getpid()} -ErrorAction SilentlyContinue
        Start-Sleep -Milliseconds 250
        {" ".join(command)}
        if ($LASTEXITCODE -eq 0) {{ Write-Host 'Updated! Run kinetiq again.' }}
        else {{ Write-Error 'Update failed. Run kinetiq update to retry.' }}
    """
    subprocess.Popen(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script])
    print("Kinetiq is closing to finish the update. Wait for uv to finish before restarting.")


def apply_update(info):
    """Apply the result already shown to the user without checking GitHub twice."""
    kind = info["install_kind"]
    repo_dir = info["repo_dir"]
    if kind not in ("git", "uv_git", "uv_local"):
        print(f"Download the latest release from {REPO_URL}")
        return 0
    checkout = repo_dir and (Path(repo_dir) / ".git").exists()
    try:
        if kind == "git" or checkout:
            subprocess.run(["git", "-C", repo_dir, "pull", "--quiet", "--ff-only"], check=True)
        if kind in ("uv_git", "uv_local"):
            if kind == "uv_local" and not checkout:
                command = ["uv", "tool", "install", "--force", GIT_URL]
            else:
                command = ["uv", "tool", "upgrade", "--reinstall-package", "kinetiq-cli", "kinetiq-cli"]
            if sys.platform == "win32":
                _upgrade_after_exit(command)
                return 0
            subprocess.run(command, check=True)
    except (OSError, subprocess.CalledProcessError) as exc:
        print(f"Update failed: {exc}", file=sys.stderr)
        return 1
    try:
        CACHE_FILE.unlink(missing_ok=True)
    except OSError:
        pass
    print("Updated! Run kinetiq again.")
    return 0
