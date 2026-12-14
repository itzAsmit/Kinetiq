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
    try:
        return importlib.metadata.version("kinetiq-cli")
    except importlib.metadata.PackageNotFoundError:
        pass
    if dist := _dist_info_dir():
        try:
            match = re.search(r'^Version:\s*(\S+)', (dist / "METADATA").read_text(encoding="utf-8"), re.M)
            if match:
                return match.group(1)
        except OSError:
            pass
    return None


def _direct_url():
    try:
        raw = importlib.metadata.distribution("kinetiq-cli").read_text("direct_url.json")
        return json.loads(raw) if raw else None
    except (importlib.metadata.PackageNotFoundError, OSError, ValueError):
        pass
    if dist := _dist_info_dir():
        try:
            return json.loads((dist / "direct_url.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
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
            if (local_path / ".git").exists():
                return {"version": version, "commit": _git_head(local_path),
                        "install_kind": "uv_local", "repo_dir": local_path}
            return {"version": version, "commit": None, "install_kind": "uv_local", "repo_dir": local_path}
    return {"version": version, "commit": None, "install_kind": "zip", "repo_dir": None}


def _fetch_text(url, headers=None, timeout=3.0):
    req = urllib.request.Request(url, headers={"User-Agent": "kinetiq-cli", **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", "replace")


def remote_info(timeout=3.0):
    """Fetch latest main commit SHA and pyproject.toml version from GitHub."""
    commit = version = None
    try:
        sha = _fetch_text(GITHUB_SHA_URL, {"Accept": "application/vnd.github.sha"}, timeout).strip().lower()
        if re.fullmatch(r"[0-9a-f]{40}", sha):
            commit = sha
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
            return f'git -C "{repo_dir}" pull --ff-only; uv tool install --force "{repo_dir}"'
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
    remote = None
    if not force:
        cached = _read_cache()
        if cached and time.time() - cached.get("_at", 0) < CHECK_TTL:
            remote = cached
    if remote is None:
        remote = remote_info(timeout=timeout)
        if not remote:
            return None
        _write_cache({"_at": time.time(), **remote})
    local = local_info()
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


def _in_uv_tool():
    return "uv" in Path(sys.executable).parts and "kinetiq-cli" in Path(sys.executable).parts


def run_update():
    """CLI handler for `kinetiq update`."""
    print("Checking GitHub for updates...")
    info = check(force=True, timeout=5.0)
    if not info:
        print("Could not reach GitHub. Check your internet connection and try again.", file=sys.stderr)
        return 1
    if not info["available"]:
        ver = f"v{info['local_version']}" if info["local_version"] else ""
        sha = f" ({info['local_commit'][:7]})" if info["local_commit"] else ""
        print(f"Kinetiq {ver}{sha} is up to date.")
        return 0
    if info["remote_version"] and info["remote_version"] != info["local_version"]:
        print(f"Update available: v{info['remote_version']} (installed: v{info['local_version'] or '?'})")
    else:
        local_sha = info["local_commit"][:7] if info["local_commit"] else "local"
        remote_sha = info["remote_commit"][:7] if info["remote_commit"] else "latest"
        print(f"Update available: {local_sha} -> {remote_sha}")

    kind = info["install_kind"]
    repo_dir = info["repo_dir"]
    if kind == "git" and repo_dir:
        res = subprocess.run(["git", "-C", repo_dir, "pull", "--ff-only"])
        if res.returncode == 0:
            CACHE_FILE.unlink(missing_ok=True)
            print("Updated! Restart Kinetiq if running.")
        return res.returncode
    if kind in ("uv_git", "uv_local"):
        if os.name == "nt" and _in_uv_tool():
            print("Windows cannot overwrite kinetiq.exe while it is running.")
            print(f"Run this command to update:\n  {info['update_cmd']}")
            return 0
        if kind == "uv_git":
            res = subprocess.run(["uv", "tool", "upgrade", "kinetiq-cli"])
        elif repo_dir and (Path(repo_dir) / ".git").exists():
            res = subprocess.run(["git", "-C", repo_dir, "pull", "--ff-only"])
            if res.returncode == 0:
                res = subprocess.run(["uv", "tool", "install", "--force", repo_dir])
        else:
            res = subprocess.run(["uv", "tool", "install", "--force", GIT_URL])
        if res.returncode == 0:
            CACHE_FILE.unlink(missing_ok=True)
            print("Updated!")
        return res.returncode
    print(f"Download the latest release from {REPO_URL}")
    return 0
