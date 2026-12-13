"""Local AI CLI discovery, current-model analysis, and preference storage."""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

from .paths import DATA

NAMES = {
    "agy": "Antigravity",
    "gemini": "Gemini",
    "claude": "Claude",
    "codex": "Codex",
    "opencode": "OpenCode",
}
HOST_HINTS = {
    "agy": ("ANTIGRAVITY_CLI", "AGY_SESSION"),
    "claude": ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT"),
    "codex": ("CODEX_SANDBOX", "CODEX_MANAGED_BY_NPM", "CODEX_HOME"),
    "gemini": ("GEMINI_CLI",),
    "opencode": ("OPENCODE", "OPENCODE_BIN_PATH"),
}
PREFERENCE = DATA / "provider.txt"
_MODEL_SLUG = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._/-]*$")
_MODEL_ALIASES = {
    "claude": [("sonnet", "Sonnet alias"), ("opus", "Opus alias"), ("haiku", "Haiku alias")],
    "gemini": [("auto", "Auto-routing"), ("pro", "Gemini Pro"), ("flash", "Gemini Flash"),
               ("flash-lite", "Gemini Flash-Lite")],
}


def executable(name):
    """Find an AI CLI binary on PATH, or Antigravity CLI in ~/.gemini/bin."""
    found = shutil.which(name)
    if found:
        return found
    # Respect mocked shutil.which in tests while finding ~/.gemini/bin/agy(.exe) in real runs.
    if name == "agy" and getattr(shutil.which, "__module__", None) == "shutil":
        binary = Path.home() / ".gemini" / "bin" / ("agy.exe" if os.name == "nt" else "agy")
        if binary.is_file():
            return str(binary)
    return None


def installed():
    return [name for name in NAMES if executable(name)]


def host():
    """Return the AI CLI hosting this process, if detected via environment hints."""
    for name, hints in HOST_HINTS.items():
        if any(os.environ.get(h) for h in hints) and executable(name):
            return name
    return None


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


def _model_store():
    return PREFERENCE.with_name("models.json")


def _read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, ValueError):
        return None


def saved_model(name):
    if name not in NAMES:
        return None
    data = _read_json(_model_store())
    if not isinstance(data, dict):
        return None
    value = data.get(name)
    return value.strip() if isinstance(value, str) and value.strip() else None


def save_model(name, model=None):
    if name not in NAMES:
        raise ValueError("Unknown AI provider")
    store = _model_store()
    data = _read_json(store)
    if not isinstance(data, dict):
        data = {}
    cleaned = model.strip() if isinstance(model, str) else ""
    if cleaned:
        data[name] = cleaned
    else:
        data.pop(name, None)
    store.parent.mkdir(parents=True, exist_ok=True)
    if data:
        store.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    else:
        store.unlink(missing_ok=True)


def configured_model(name):
    """Best-effort detection of the model currently configured inside the AI CLI itself."""
    home = Path.home()
    if name == "agy":
        if os.environ.get("ANTIGRAVITY_MODEL"):
            return os.environ["ANTIGRAVITY_MODEL"].strip()
        data = _read_json(home / ".gemini" / "antigravity-cli" / "settings.json")
        if isinstance(data, dict):
            model = data.get("model")
            if isinstance(model, str) and model.strip():
                return model.strip()
            if isinstance(model, dict) and isinstance(model.get("name"), str) and model["name"].strip():
                return model["name"].strip()
        return None
    if name == "codex":
        codex_home = Path(os.environ["CODEX_HOME"]) if os.environ.get("CODEX_HOME") else home / ".codex"
        cfg = codex_home / "config.toml"
        try:
            for raw in cfg.read_text(encoding="utf-8-sig").splitlines():
                line = raw.split("#", 1)[0].strip()
                if line.startswith("["):
                    break
                match = re.match(r'^model\s*=\s*["\']([^"\']+)["\']', line)
                if match:
                    return match.group(1).strip()
        except (OSError, UnicodeError):
            pass
        return None
    if name == "claude":
        if os.environ.get("ANTHROPIC_MODEL"):
            return os.environ["ANTHROPIC_MODEL"].strip()
        claude_dir = (Path(os.environ["CLAUDE_CONFIG_DIR"]) if os.environ.get("CLAUDE_CONFIG_DIR")
                      else home / ".claude")
        data = _read_json(claude_dir / "settings.json")
        if isinstance(data, dict):
            if isinstance(data.get("model"), str) and data["model"].strip():
                return data["model"].strip()
            env = data.get("env")
            if isinstance(env, dict) and isinstance(env.get("ANTHROPIC_MODEL"), str) and env["ANTHROPIC_MODEL"].strip():
                return env["ANTHROPIC_MODEL"].strip()
        return None
    if name == "gemini":
        if os.environ.get("GEMINI_MODEL"):
            return os.environ["GEMINI_MODEL"].strip()
        data = _read_json(home / ".gemini" / "settings.json")
        if isinstance(data, dict):
            model = data.get("model")
            if isinstance(model, str) and model.strip():
                return model.strip()
            if isinstance(model, dict) and isinstance(model.get("name"), str) and model["name"].strip():
                return model["name"].strip()
        return None
    if name == "opencode":
        cfg_dir = (Path(os.environ["OPENCODE_CONFIG_DIR"]) if os.environ.get("OPENCODE_CONFIG_DIR")
                   else home / ".config" / "opencode")
        for filename in ("opencode.json", "config.json"):
            data = _read_json(cfg_dir / filename)
            if isinstance(data, dict) and isinstance(data.get("model"), str) and data["model"].strip():
                return data["model"].strip()
        return None
    return None


def available_models(name):
    """Return [(model_id, hint)] choices discovered for `name`."""
    choices = []
    seen = set()

    def add(model_id, hint=""):
        slug = (model_id or "").strip()
        if slug and slug not in seen and _MODEL_SLUG.fullmatch(slug):
            seen.add(slug)
            choices.append((slug, hint))

    current_default = configured_model(name)
    if current_default:
        add(current_default, "CLI default")

    if name == "agy" and (exe := executable("agy")):
        try:
            env = dict(os.environ, NO_COLOR="1")
            result = subprocess.run([exe, "models"], capture_output=True, text=True,
                                    encoding="utf-8", errors="replace", timeout=15, env=env, check=True)
            for line in result.stdout.splitlines():
                if "\t" in line:
                    slug, _, display = line.partition("\t")
                    add(slug, display.strip())
        except (OSError, subprocess.SubprocessError):
            pass
    elif name == "codex" and (exe := executable("codex")):
        try:
            env = dict(os.environ, NO_COLOR="1")
            result = subprocess.run([exe, "debug", "models"], capture_output=True, text=True,
                                    encoding="utf-8", errors="replace", timeout=10, env=env, check=True)
            catalog = json.loads(result.stdout.lstrip("\ufeff")).get("models", [])
            for entry in catalog:
                slug = entry.get("slug", "")
                if entry.get("visibility") == "list" and slug:
                    display = (entry.get("display_name") or "").strip()
                    add(slug, display if display and display.lower() != slug.lower() else "")
        except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, AttributeError):
            pass
    elif name == "opencode" and (exe := executable("opencode")):
        try:
            env = dict(os.environ, NO_COLOR="1")
            result = subprocess.run([exe, "models"], capture_output=True, text=True,
                                    encoding="utf-8", errors="replace", timeout=10, env=env, check=True)
            for line in result.stdout.splitlines():
                token = line.strip().split()[0] if line.strip() else ""
                if "/" in token or token == current_default:
                    add(token, "")
        except (OSError, subprocess.SubprocessError):
            pass

    for slug, hint in _MODEL_ALIASES.get(name, ()):
        add(slug, hint)
    return choices


def analyze(name=None):
    """Inspect the active AI CLI, installed providers, and configured/selected models."""
    found = installed()
    detected_host = host()
    saved_cli = saved()
    active = name or saved_cli or detected_host or (found[0] if found else None)
    configured = {cli: configured_model(cli) for cli in found}
    selected = saved_model(active) if active else None
    return {
        "host": detected_host,
        "saved": saved_cli,
        "installed": found,
        "active": active,
        "configured": configured,
        "selected_model": selected,
        "effective_model": selected or (configured.get(active) if active else None),
    }
