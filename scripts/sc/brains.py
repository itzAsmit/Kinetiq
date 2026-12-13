"""Who reads the transcript and picks the moments. Each backend is a coding-agent CLI the
user is already signed in to, so it runs on their own subscription (no API keys):

  claude    Claude Code       claude -p                       (prompt on stdin)
  codex     OpenAI Codex CLI  codex exec -                    (prompt on stdin)
  gemini    Gemini CLI        gemini -p "..."                 (prompt on stdin)
  opencode  OpenCode          opencode run "read <file> ..."  (prompt in a file)
  agent     no CLI call: prompts are written to files and the agent running this
            skill answers them itself, then runs the same command again.
"""

import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Optional

from . import providers
from .common import Problem, check_cancelled, say

ORDER = ("agy", "claude", "codex", "gemini", "opencode")
HOST_HINTS = providers.HOST_HINTS

TIMEOUT = 900


class NeedAgent(Exception):
    """Agent mode: some prompt files still need an answer file."""

    def __init__(self, waiting):
        super().__init__(f"{len(waiting)} part(s) waiting for answers")
        self.waiting = waiting


class ConfigurationError(Problem):
    """A provider configuration needs attention before a retry can succeed."""


class UnsupportedModel(ConfigurationError):
    def __init__(self, name):
        self.name = name
        super().__init__(f"Codex rejected '{name}' for this ChatGPT account. "
                         "Choose an available model with --model or select another provider.")


def _catalog_choice(rejected):
    """Use only visible models reported by the same Codex CLI, never the desktop cache."""
    try:
        result = subprocess.run([shutil.which("codex") or "codex", "debug", "models"],
                                capture_output=True, timeout=20, env=_child_env(), check=True)
        catalog = json.loads(result.stdout)["models"]
        for entry in catalog:
            name = entry.get("slug", "")
            if (entry.get("visibility") == "list" and name != rejected
                    and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]*", name)):
                return name
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, AttributeError):
        pass
    return None


def picker(brain, model, folder):
    """Share a single model decision across this video's parallel transcript parts."""
    lock = threading.Lock()
    fallback = None
    checked = False

    def request(prompt):
        nonlocal fallback, checked
        selected = model or fallback
        try:
            return ask(brain, prompt, selected, folder)
        except UnsupportedModel as exc:
            if selected or brain != "codex":
                raise
            with lock:
                if not checked:
                    fallback = _catalog_choice(exc.name)
                    checked = True
                    if fallback:
                        say(f"Codex rejected {exc.name}. Using {fallback} for this video.", "warn")
                if not fallback:
                    raise
            return ask(brain, prompt, fallback, folder)

    return request


class SignedOut(Problem):
    """The brain CLI is installed but not logged in: stop instead of retrying every part."""


def choose(wanted="auto"):
    if wanted and wanted != "auto":
        if wanted != "agent" and not providers.executable(wanted):
            raise Problem(f"--brain {wanted}: the '{wanted}' command is not installed or not on "
                          f"PATH. Use --brain agent to let the current agent pick the moments.")
        return wanted
    for name, hints in HOST_HINTS.items():
        if any(os.environ.get(h) for h in hints) and providers.executable(name):
            return name
    for name in ORDER:
        if providers.executable(name):
            return name
    return "agent"


def _child_env():
    env = dict(os.environ)
    # A nested `claude -p` refuses to start if it thinks it's inside another session.
    for key in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT"):
        env.pop(key, None)
    env["NO_COLOR"] = "1"
    return env


def _call(cmd, stdin_text=None, cwd=None):
    check_cancelled()
    exe = providers.executable(cmd[0]) or cmd[0]
    try:
        proc = subprocess.run([exe, *cmd[1:]], input=stdin_text, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=TIMEOUT,
                              env=_child_env(), cwd=cwd)
    except subprocess.TimeoutExpired as exc:
        raise Problem(f"{cmd[0]} did not answer within {TIMEOUT // 60} min") from exc
    check_cancelled(proc.returncode)
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip().splitlines()
        if cmd[0] == "codex":
            errors = [line for line in detail if line.startswith("ERROR:")]
            for line in errors:
                match = re.search(r"The '([^']+)' model is not supported when using Codex "
                                  r"with a ChatGPT account", line, re.I)
                if match:
                    raise UnsupportedModel(match[1])
            if errors:
                detail = list(dict.fromkeys(errors))
        if cmd[0] == "claude" and "settings files did not load" in proc.stderr.lower():
            raise ConfigurationError(
                "Claude could not load its settings. Check the JSON in the listed files "
                "or select another AI provider.\n  " + "\n  ".join(detail[-10:])[-1500:])
        text = " | ".join(detail[-6:])[-1000:] or f"exit code {proc.returncode}"
        low = text.lower()
        if any(k in low for k in ("authenticate", "login", "log in", "oauth", "unauthorized",
                                  "api key", "credentials", "not logged")):
            raise SignedOut(f"the {cmd[0]} CLI is not signed in ({text[:160]}). Sign in once by "
                            f"running `{cmd[0]}` in a terminal (Claude Code: /login), or use "
                            f"--brain agent to let the current agent pick the moments.")
        raise Problem(f"{cmd[0]} failed: " + text)
    return proc.stdout


def ask(brain, prompt, model=None, scratch: Optional[Path] = None):
    """Send one prompt, return the raw text reply."""
    scratch = scratch or Path(tempfile.gettempdir())
    if brain == "agy":
        base = ["agy", *(["--model", model] if model else []), "--disable-slash-commands",
                "--output-format", "text"]
        if len(prompt) <= 24000:
            return _call([*base, "-p", prompt], cwd=str(scratch))
        task = scratch / f"agy_task_{os.getpid()}_{id(prompt)}.txt"
        task.write_text(prompt, encoding="utf-8")
        try:
            return _call([*base, "-p", f"Read the file {task} and do exactly what it asks. "
                          "Reply with only the JSON array it asks for"], cwd=str(scratch))
        finally:
            task.unlink(missing_ok=True)
    if brain == "claude":
        return _call(["claude", "-p", *(["--model", model] if model else [])], prompt)
    if brain == "codex":
        out = scratch / f"codex_reply_{os.getpid()}_{id(prompt)}.txt"
        try:
            _call(["codex", "exec", "--skip-git-repo-check", "--sandbox", "read-only",
                   "--color", "never", "--output-last-message", str(out),
                   *(["-m", model] if model else []), "-"], prompt, cwd=str(scratch))
            return out.read_text(encoding="utf-8")
        finally:
            out.unlink(missing_ok=True)
    if brain == "gemini":
        return _call(["gemini", *(["-m", model] if model else []), "-p",
                      "Follow the instructions in the text above and reply with only the JSON array"],
                     prompt, cwd=str(scratch))
    if brain == "opencode":
        task = scratch / f"opencode_task_{os.getpid()}_{id(prompt)}.txt"
        task.write_text(prompt, encoding="utf-8")
        try:
            return _call(["opencode", "run", *(["-m", model] if model else []),
                          f"Read the file {task} and do exactly what it asks. "
                          f"Reply with only the JSON array it asks for"], cwd=str(scratch))
        finally:
            task.unlink(missing_ok=True)
    raise Problem(f"unknown brain '{brain}'")
