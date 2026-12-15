#!/usr/bin/env python3
"""Kinetiq: long streams and videos in, ready-to-post vertical clips out.

Run with any Python 3; it switches itself into the private env made by setup_env.py.

    kinetiq.py setup
    kinetiq.py doctor
    kinetiq.py find  --topic "Valorant"
    kinetiq.py clip  URL [URL ...] --topic "Valorant"
    kinetiq.py clip  --find --topic "GTA 6" --count 5
"""

__author__ = "Asmit Biswas"

import os
import signal
import subprocess
import sys
from io import TextIOWrapper
from pathlib import Path

HERE = Path(__file__).resolve().parent
if __package__:
    from .sc.paths import VENV, VENV_PY
else:
    from sc.paths import VENV, VENV_PY


def in_venv():
    try:
        return Path(sys.prefix).resolve() == VENV.resolve()
    except OSError:
        return False


def prompt(label, *, number=False, optional=False):
    from sc.terminal import BLUE, console
    while True:
        console.print("  " + label + " ", style="bold " + BLUE, end="")
        value = input().strip()
        if not value and optional:
            return ""
        if number:
            if value.isascii() and value.isdigit() and 0 < len(value) <= 9 and int(value):
                return value
            print("  Enter a positive whole number.")
        elif value:
            return value


def run_child(command, **kwargs):
    """The foreground child receives console Ctrl+C too. Let it clean up before returning."""
    previous = signal.signal(signal.SIGINT, lambda *_: None)
    try:
        return subprocess.call(command, **kwargs)
    except KeyboardInterrupt:
        return 130
    finally:
        signal.signal(signal.SIGINT, previous)


def run_interactive(args):
    """Offer the same login choices for a menu job and a single link at a terminal."""
    from sc import cli, terminal as ui

    login = []
    while True:
        status = cli.main([*args, *login], login_retry=bool(login))
        if status != cli.YOUTUBE_ACCESS_EXIT:
            return status
        original = cli.parser().parse_args(args)
        if original.find or original.cookies or len(original.urls) != 1:
            return status
        options = [
            ("1", "Retry without login", "After verification"),
            ("2", "Use browser login", "This video only"),
            ("3", "Use a local video", "Keep clip settings"),
            ("4", "Use cookies.txt", "Private temporary copy"),
        ]
        if login:
            if login[0] == "--cookies-file":
                options.append(("r", "Retry with cookies.txt", "Same file"))
            else:
                browser = login[1].partition(":")[0].capitalize()
                options.append(("r", f"Retry with {browser}", "Same profile"))
        choice = ui.choose("YouTube access", options + [("q", "Back to main menu", "")],
                           default=len(options) - 1 if login else 1)
        if choice == "q":
            return status
        if choice == "r":
            continue
        login = []
        if choice == "2":
            selected = ui.choose_browser()
            if not selected:
                return status
            login = ["--cookies", selected]
        elif choice in ("3", "4"):
            label = "Local video" if choice == "3" else "Netscape cookies.txt"
            while True:
                value = prompt(f"{label} path [Enter to cancel] >", optional=True)
                if not value:
                    return status
                path = Path(value.strip('"').strip("'")).expanduser()
                if path.is_file():
                    if choice == "4":
                        login = ["--cookies-file", str(path.resolve())]
                    else:
                        args = args.copy()
                        args[args.index(original.urls[0])] = str(path.resolve())
                    break
                ui.console.print("  File not found.", style=ui.GOLD)


def _start_update_check():
    """Check GitHub in the background without ever blocking menu startup."""
    import threading
    if __package__:
        from .sc import updater
    else:
        from sc import updater

    result = {}

    def worker():
        try:
            result["info"] = updater.check(timeout=2.0)
        except Exception:  # noqa: BLE001
            pass

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    return thread, result


def menu():
    from sc import installation, providers, terminal as ui
    if sys.stdin.isatty() and ui.console.is_terminal:
        from importlib.util import find_spec
        if find_spec("readchar") is None:
            raise ModuleNotFoundError(name="readchar")
    update_thread, update_box = _start_update_check()
    ui.banner()
    if not installation.ensure(startup=True):
        return 0
    update_thread.join(timeout=0.5)
    update_info = update_box.get("info")
    if update_info and update_info.get("available"):
        ver = (f"v{update_info['remote_version']} " if update_info.get("remote_version")
               and update_info["remote_version"] != update_info.get("local_version") else "")
        ui.console.print(
            f"  !  Update available {ver}on GitHub — run: {update_info['update_cmd']}\n",
            style=ui.GOLD,
        )
    brain = ui.provider(providers.saved(), startup=True)
    model = providers.saved_model(brain) if brain else None
    while True:
        active = providers.NAMES[brain] if brain else "Not selected"
        choice = ui.choose(f"Main menu  ·  AI: {active}", ui.ACTIONS)
        if choice == "q":
            return 0
        ui.console.print("  › " + ui.ACTIONS[int(choice) - 1][1], style="bold " + ui.MINT)
        if choice == "4":
            ui.ai_summary(providers.analyze(brain))
            brain, backed_out = ui._pick_provider(brain)
            if not backed_out and brain:
                model = ui.select_model(brain, providers.saved_model(brain))
            else:
                model = providers.saved_model(brain) if brain else None
            continue
        elif choice == "5":
            if not installation.ensure(startup=False):
                continue
            args = ["doctor"]
        else:
            if choice in ("1", "3") and (not brain or brain not in providers.installed()):
                brain = ui.provider(brain)
                if not brain:
                    continue
                model = providers.saved_model(brain)
            if choice == "1":
                url = prompt("Video URL or local file path >")
                args = ["clip", url]
            else:
                topic = prompt("Topic >")
                args = ["find"] if choice == "2" else ["clip", "--find"]
                args.append("--topic=" + topic)
                count = prompt("Number of streams [1] >", number=True, optional=True)
                args.extend(["--count", count or "1"])
            if choice in ("1", "3") and brain:
                clips = prompt("Number of Clips >", number=True, optional=True)
                if clips:
                    args.extend(["--clips", clips])
                focus = prompt("What should the AI look for? [Press Enter to skip] >", optional=True)
                if focus:
                    args.append("--focus=" + focus)
                args.extend(["--brain", brain])
                if model:
                    args.extend(["--model", model])
        run_child([sys.executable, str(Path(__file__).resolve()), *args])
        ui.console.print()


def main():
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, TextIOWrapper):
            stream.reconfigure(encoding="utf-8", errors="replace")
    sys.path.insert(0, str(HERE))
    args = sys.argv[1:]
    if not args:
        try:
            return menu()
        except ModuleNotFoundError as exc:
            if exc.name not in ("readchar", "rich"):
                raise
            if not in_venv() and VENV_PY.exists():
                return run_child([str(VENV_PY), str(Path(__file__).resolve())])
            print("Terminal libraries missing. Run kinetiq setup.", file=sys.stderr)
            return 1
        except (KeyboardInterrupt, EOFError):
            print()
            return 0
    if args[:1] == ["setup"]:
        if len(args) > 1:
            from sc.cli import parser
            parser().parse_args(args)
        return run_child([sys.executable, str(HERE / "setup_env.py"), *args[1:]])
    if args == ["update"]:
        from sc.updater import run_update
        return run_update()
    if args == ["doctor"] and not in_venv():
        from sc.installation import inspect_install
        issues = inspect_install()
        if issues:
            for message in issues.values():
                print(f"  Missing  {message}")
            print("Run kinetiq and choose Repair to fix the installation.")
            return 1
    if not in_venv() and not any(a in ("-h", "--help") for a in args):
        if not VENV_PY.exists():
            print("Run 'kinetiq setup' to install video tools and models.", file=sys.stderr)
            sys.exit(1)
        env = dict(os.environ)
        bin_dir = str(VENV_PY.parent)
        env["PATH"] = bin_dir + os.pathsep + env.get("PATH", "")
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        return run_child([str(VENV_PY), str(Path(__file__).resolve()), *args], env=env)

    os.environ["PATH"] = str(VENV_PY.parent) + os.pathsep + os.environ.get("PATH", "")
    from sc.cli import main as cli_main
    try:
        if args[0] == "clip" and sys.stdin.isatty():
            return run_interactive(args)
        return cli_main(args) or 0
    except ModuleNotFoundError as exc:
        print(f"Missing dependency {exc.name}. Run kinetiq setup.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
