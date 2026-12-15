"""Terminal presentation shared by the lightweight launcher and the processing environment."""

import os
import re
import subprocess
import sys
from functools import lru_cache

from rich import box
from rich.console import Console, Group
from rich.live import Live
from rich.panel import Panel
from rich.progress import BarColumn, Progress, SpinnerColumn, TextColumn, TimeElapsedColumn
from rich.table import Table
from rich.text import Text

from . import browsers, providers

console = Console(markup=False, highlight=False, emoji=False)
MINT = "#5eead4"
BLUE = "#7dd3fc"
MUTED = "#94a3b8"
GOLD = "#fbbf24"
RED = "#fb7185"
LOGO = """██╗  ██╗██╗███╗   ██╗███████╗████████╗██╗ ██████╗
██║ ██╔╝██║████╗  ██║██╔════╝╚══██╔══╝██║██╔═══██╗
█████╔╝ ██║██╔██╗ ██║█████╗     ██║   ██║██║   ██║
██╔═██╗ ██║██║╚██╗██║██╔══╝     ██║   ██║██║▄▄ ██║
██║  ██╗██║██║ ╚████║███████╗   ██║   ██║╚██████╔╝
╚═╝  ╚═╝╚═╝╚═╝  ╚═══╝╚══════╝   ╚═╝   ╚═╝ ╚══▀▀═╝"""
ACTIONS = [
    ("1", "Clip a video or stream", "URL or local file"),
    ("2", "Find streams", "Search by topic"),
    ("3", "Find and clip", "Search and render"),
    ("4", "Change model", "Installed AI tools"),
    ("5", "Check & repair", "Installation and GPU"),
    ("q", "Quit", ""),
]


def banner():
    console.print()
    rows = LOGO.splitlines()
    if console.width < max(map(len, rows)):
        rows = [" ".join(line) for line in (
            ("█   █", "███", "█   █", "█████", "█████", "███", " ███ "),
            ("█  █ ", " █ ", "██  █", "█    ", "  █  ", " █ ", "█   █"),
            ("███  ", " █ ", "█ █ █", "████ ", "  █  ", " █ ", "█   █"),
            ("█  █ ", " █ ", "█  ██", "█    ", "  █  ", " █ ", "█  ██"),
            ("█   █", "███", "█   █", "█████", "  █  ", "███", " ████"),
        )]
    width = max(map(len, rows))
    if console.width >= width:
        for row, color in zip(rows, ("#a7f3d0", "#6ee7c8", MINT,
                                                  "#34d3d4", "#38bdf8", BLUE)):
            console.print(row, style="bold " + color)
    else:
        width = min(console.width, 60)
        console.print("Kinetiq".center(width), style="bold " + MINT)
    console.print()
    console.print("Turn hours into highlights.".center(width), style="bold")
    console.print("Local-first · Open-source · CLI-native".center(width), style=MUTED)
    console.print("~Made by Asmit !!", width=width, justify="right", style="italic #999999")
    console.print()


def _choices(title, options, active):
    table = Table.grid(padding=(0, 1), expand=True)
    table.add_column(width=2)
    table.add_column(width=2)
    table.add_column(ratio=3)
    wide = console.width >= 54
    if wide:
        table.add_column(ratio=2, justify="right")
    for i, (key, label, hint) in enumerate(options):
        chosen = active == i
        style = "bold " + MINT if chosen else ""
        row = [Text("›" if chosen else "", style), Text(key.upper(), style or MUTED),
               Text(label, style)]
        if wide:
            row.append(Text(hint, MINT if chosen else MUTED))
        table.add_row(*row)
    return Panel(table, title=Text(" " + title + " ", "bold " + BLUE), title_align="left",
                 width=min(60, console.width), border_style="#475569", padding=(0, 1))


def choose(title, options, default=0):
    keys = [item[0] for item in options]
    if not (sys.stdin.isatty() and console.is_terminal) or console.is_dumb_terminal:
        console.print(_choices(title, options, None))
        while True:
            answer = input("  Choose > ").strip().lower()
            if not answer:
                return keys[default]
            if answer in keys:
                return answer
            for key, label, _ in options:
                if answer == label.lower():
                    return key
    import readchar

    def view():
        return Group(_choices(title, options, index),
                     Text("  ↑ ↓  Navigate    Enter  Select    Key  Shortcut", MUTED))

    index = default
    with Live(view(), console=console, transient=True, auto_refresh=False) as live:
        while True:
            key = readchar.readkey()
            if key in (readchar.key.UP, readchar.key.DOWN):
                index = (index + (1 if key == readchar.key.DOWN else -1)) % len(keys)
                live.update(view(), refresh=True)
            elif key in ("\r", "\n"):
                return keys[index]
            elif key.lower() in keys:
                return key.lower()
            elif key in ("\x04", "\x1a"):
                raise EOFError


def choose_browser():
    shortcuts = "123456789abcdefghijklmnoprstuvwxyz"  # Q is reserved for Cancel.
    options = []
    values = {}
    for name, profiles in browsers.detected().items():
        single = name in ("opera", "safari")
        for path in (profiles[:1] if single else profiles):
            index = len(options)
            # Shortcuts are one keystroke. Additional profiles remain arrow-selectable.
            key = shortcuts[index] if index < len(shortcuts) else str(index + 1)
            label = name.capitalize()
            if not single and len(profiles) > 1:
                label += " · " + path.name
            values[key] = name if single else f"{name}:{path.name}"
            options.append((key, label, ""))
    if not options:
        console.print("  No supported browser profiles found. Sign in to YouTube in a browser "
                      "and retry, or use a local video.", style=GOLD)
        return None
    console.print("  Choose a profile that can play this video. Kinetiq reads it once and "
                  "keeps a temporary copy of YouTube cookies until this job ends.", style=GOLD)
    if sys.platform == "win32":
        console.print("  Exit the browser first if it locks its cookies while running.", style=MUTED)
    selected = choose("Browser profiles", options + [("q", "Cancel", "")], default=len(options))
    return values.get(selected)


def _pick_provider(current=None, *, startup=False):
    names = providers.installed()
    if current and current not in names:
        console.print(f"  {providers.NAMES[current]} is no longer on PATH.", style=GOLD)
        current = None
    if current and startup:
        return current, False
    if not names:
        console.print("  No AI CLI found. Install and sign in to Antigravity CLI (agy), Claude, Codex "
                      "or OpenCode, then restart Kinetiq. Stream search is still available.", style=GOLD)
        return None, False
    host = providers.host()
    rows = []
    for i, name in enumerate(names, 1):
        tags = ["Current" if name == current else "Installed"]
        if name == host:
            tags.append("Active session")
        rows.append((str(i), providers.NAMES[name], " · ".join(tags)))
    console.print("  Choose the AI tool that will rank highlights.", style=BLUE)
    default_idx = names.index(current) if current else (names.index(host) if host in names else 0)
    selected = choose("Choose model" if startup else "Change model",
                      rows + [("q", "Skip for now" if startup else "Back", "")],
                      default_idx)
    if selected == "q":
        return current, True
    chosen = names[int(selected) - 1]
    try:
        providers.save(chosen)
    except OSError as exc:
        console.print(f"  Using this choice for this session only. Could not save it: {exc}", style=GOLD)
    return chosen, False


def provider(current=None, *, startup=False):
    return _pick_provider(current, startup=startup)[0]


def ai_summary(info):
    """Display what AI CLI and models were detected on this machine."""
    console.print("  AI environment", style="bold " + BLUE)
    if info["host"]:
        console.print(f"    Active session  {providers.NAMES[info['host']]}", style=MINT)
    if info["active"]:
        name = providers.NAMES[info["active"]]
        effective = info["effective_model"] or "CLI default"
        mode = "selected" if info["selected_model"] else "CLI default"
        console.print(f"    Current AI      {name} · {effective} ({mode})", style=MINT)
    for cli in info["installed"]:
        configured = info["configured"].get(cli) or "default"
        console.print(f"    Installed       {providers.NAMES[cli]} ({configured})", style=MUTED)
    console.print()


def select_model(brain, current=None):
    """Analyze models available for `brain` and let the user pick any one (or CLI default)."""
    if not brain:
        return None
    configured = providers.configured_model(brain)
    models = providers.available_models(brain)
    if current and all(slug != current for slug, _ in models):
        models.insert(0, (current, "Selected"))
    default_hint = f"Use {configured}" if configured else "Use CLI setting"
    rows = [("0", "CLI default", ("Current · " if not current else "") + default_hint)]
    keys = [ch for ch in "123456789abdefghijklmnoprstuvwxyz" if ch != "c"]
    entries = []
    default_idx = 0
    for key, (slug, hint) in zip(keys, models):
        tags = []
        if slug == current:
            tags.append("Current")
            default_idx = len(rows)
        if hint:
            tags.append(hint)
        rows.append((key, slug, " · ".join(tags)))
        entries.append((key, slug))
    rows.append(("c", "Custom model", "Type any model name"))
    rows.append(("q", "Keep current", ""))
    selected = choose(f"{providers.NAMES[brain]} models", rows, default_idx)
    if selected == "q":
        return current
    if selected == "0":
        chosen = None
    elif selected == "c":
        console.print("  Model name [Enter to cancel] ", style="bold " + BLUE, end="")
        typed = input().strip()
        if not typed:
            return current
        chosen = typed
    else:
        chosen = dict(entries)[selected]
    try:
        providers.save_model(brain, chosen)
    except OSError as exc:
        console.print(f"  Using this model for this session only. Could not save it: {exc}", style=GOLD)
    return chosen


def message(prefix, label, msg, kind):
    style = {"good": MINT, "warn": GOLD, "bad": RED, "step": BLUE}.get(kind, MUTED)
    line = Text(prefix, style=MUTED)
    if label:
        line.append(label + "  ", style="bold " + BLUE)
    line.append(msg, style=style)
    console.print(line, soft_wrap=not console.is_terminal)


def progress():
    return Progress(SpinnerColumn(style=MINT), TextColumn("{task.description}", markup=False),
                    BarColumn(bar_width=None, complete_style=MINT, finished_style=MINT,
                              pulse_style=BLUE),
                    TextColumn("{task.fields[count]}", style=BLUE, markup=False),
                    TimeElapsedColumn(), console=console, transient=True,
                    disable=not console.is_terminal or console.is_dumb_terminal,
                    refresh_per_second=8)


class StreamProgress:
    """One live row per stream. Unknown totals pulse until measured work is available."""

    def __init__(self, display, number):
        self.display = display
        self.label = f"#{number}"
        self.task = None
        self.transfer_task = None
        self.has_percent = False
        self.stage = ""

    def begin(self, stage):
        self.close()
        self.stage = stage
        if self.display.disable:
            console.print(f"  {self.label}  ·  {stage}")
        self.task = self.display.add_task(f"{self.label}  {stage}", total=None, count="")

    def update(self, completed, total):
        count = f"{int(completed)}/{total}"
        if total:
            count += f"  {int(completed * 100 / total):3d}%"
        self.display.update(self.task, completed=completed, total=total,
                            count=count)

    def detail(self, text):
        self.end_transfer()
        self.display.update(self.task, description=f"{self.label}  {self.stage} · {text}")

    def transfer(self, text, fraction):
        # Keep transfer percentages separate from the number of finished clips.
        if fraction is None and self.has_percent:
            self.end_transfer()
        self.has_percent = fraction is not None
        if self.transfer_task is None:
            self.display.update(self.task, visible=False)
            self.transfer_task = self.display.add_task("", total=None, count="")
        task = self.transfer_task
        description = f"{self.label}  {self.stage} · {text}"
        if fraction is None:
            self.display.update(task, description=description, count="")
        else:
            self.display.update(task, description=description, total=100,
                                completed=fraction * 100, count=f"{fraction:.0%}")

    def end_transfer(self):
        self.has_percent = False
        if self.transfer_task is not None:
            self.display.remove_task(self.transfer_task)
            self.transfer_task = None
            self.display.update(self.task, visible=True)

    def close(self):
        self.end_transfer()
        if self.task is not None:
            self.display.remove_task(self.task)
            self.task = None


@lru_cache(maxsize=1)
def gpu():
    """Read adapter names independently from FFmpeg's encoder capability test."""
    if os.name == "nt":
        cmd = ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
               "(Get-CimInstance Win32_VideoController).Name"]
        pattern = r"^(.+)$"
    elif sys.platform == "darwin":
        cmd = ["system_profiler", "SPDisplaysDataType"]
        pattern = r"Chipset Model:\s*(.+)"
    else:
        cmd = ["lspci"]
        pattern = r"(?:VGA compatible|3D|Display) controller:\s*(.+)"
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=5)
        names = re.findall(pattern, result.stdout, re.MULTILINE)
        if names:
            return " / ".join(dict.fromkeys(names))
    except (OSError, subprocess.TimeoutExpired):
        pass
    return "Adapter name unavailable"


def duration(seconds):
    if seconds < 60:
        return f"{seconds:.1f}s"
    mins, secs = divmod(int(seconds), 60)
    return f"{mins}:{secs:02d}"


def streams(found):
    if not found:
        return
    console.rule("Stream results", style=BLUE)
    for i, stream in enumerate(found, 1):
        seconds = int(stream["seconds"])
        length = f"{seconds // 3600}h{seconds // 60 % 60:02d}m" if seconds else ""
        views = f"{stream['views']:,} views" if stream["views"] else ""
        line = Text(f"  {i:02d}  {stream['name']}", "bold " + MINT)
        if stream["live"]:
            line.append("  LIVE", "bold " + RED)
        line.append("  " + "  ·  ".join(filter(None, (views, length, stream["from"]))), MUTED)
        console.print(line)
        console.print("      " + stream["title"])
        console.print("      " + stream["url"], style=BLUE, soft_wrap=True)
        console.print()


def summary(results, failures, waiting, elapsed):
    count = sum(len(r["clips"]) for r in results)
    missed = sum(r["missed"] for r in results)
    title = "Output summary" if count else "No clips saved"
    console.rule(Text(title, "bold " + (MINT if count else GOLD)), style="#475569")
    console.print(f"  {count} saved  ·  {len(results)} streams rendered  ·  "
                  f"{len(failures)} streams failed  ·  {duration(elapsed)} elapsed", style="bold")
    if missed or waiting:
        console.print(f"  {missed} renders failed  ·  {len(waiting)} transcript parts waiting",
                      style=GOLD)
    for result in results:
        console.print("\n  " + result["name"] + "  /  " + result["title"], style="bold " + BLUE)
        if result.get("clip_note"):
            console.print("  " + result["clip_note"], style=GOLD)
        table = Table(box=box.SIMPLE, expand=True, header_style="bold " + MUTED, padding=(0, 1))
        table.add_column("Rank", justify="right", style=MUTED)
        table.add_column("Score", justify="right", style="bold " + MINT)
        table.add_column("Length", justify="right")
        table.add_column("Highlight / File", ratio=1)
        for rank, clip in enumerate(sorted(result["clips"], key=lambda c: -(c["score"] or 0)), 1):
            name = Text(clip["title"] or clip["type"] or "Highlight")
            name.append("\n" + clip["file"], style=MUTED)
            score = "Unranked" if clip["score"] is None else str(clip["score"])
            table.add_row(str(rank), score, duration(clip["seconds"]), name)
        console.print(table)
        console.print(f"  {duration(result['covered'])} processed in {duration(result['elapsed'])}",
                      style="bold")
        console.print("  " + "  ·  ".join(f"{k} {duration(v)}" for k, v in result["times"].items()),
                      style=MUTED)
        console.print("  " + str(result["outdir"]), style=MINT, soft_wrap=True)
        console.print("  POSTING.md  ·  clips.json", style=MUTED)
    console.print()
