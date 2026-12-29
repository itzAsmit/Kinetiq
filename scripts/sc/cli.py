"""Command line: find / clip / doctor."""

import argparse
import shutil
import sys
import time
from copy import copy
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

from . import browsers, ffmpeg_tools, providers

AGENT_EXIT = 3
YOUTUBE_ACCESS_EXIT = 4


def _browser(value):
    # Profile discovery is deferred until a download actually needs the login.
    if value.partition(":")[0].lower() not in browsers.SUPPORTED:
        raise argparse.ArgumentTypeError("Choose a supported browser: " + ", ".join(browsers.SUPPORTED))
    return value


def _common(p):
    p.add_argument("--topic", help='what the clips are about, e.g. "GTA 6", "Valorant", "chess"')
    p.add_argument("--keywords", help="comma-separated words a title must contain (default: the topic)")
    login = p.add_mutually_exclusive_group()
    login.add_argument("--cookies", type=_browser, metavar="BROWSER[:PROFILE]",
                       help='browser login for this job if YouTube blocks anonymous access, '
                            'e.g. helium or "helium:Profile 1". '
                            'Supported browsers: ' + ", ".join(browsers.SUPPORTED))
    login.add_argument("--cookies-file", "--cookie-file", dest="cookies", type=browsers.cookie_file,
                       metavar="PATH", help="use a private copy of cookies.txt if YouTube blocks anonymous access")


def parser():
    p = argparse.ArgumentParser(prog="kinetiq", description="Long streams in, vertical clips out.")
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("setup", help="install dependencies and download models")

    f = sub.add_parser("find", help="list the biggest recent streams for a topic")
    _common(f)
    f.add_argument("--count", type=int, default=8)
    f.add_argument("--when", choices=["hour", "today", "week", "month"])
    f.add_argument("--search", help="exact YouTube search words (default: '<topic> stream')")

    c = sub.add_parser("clip", help="make clips from streams")
    _common(c)
    c.add_argument("urls", nargs="*", help="stream / video links (YouTube, Twitch, Kick, ...)")
    c.add_argument("--find", action="store_true", help="find streams for --topic and clip them")
    c.add_argument("--count", type=int, default=5, help="with --find: how many streams")
    c.add_argument("--when", choices=["hour", "today", "week", "month"])
    c.add_argument("--search", help="with --find: exact YouTube search words")
    c.add_argument("--clips", type=int, help="clips per stream (default 3)")
    c.add_argument("--focus", help='extra direction for the picker, e.g. "clutch rounds and rage"')
    c.add_argument("--brain", default=providers.saved() or "auto",
                   choices=["auto", *providers.NAMES, "agent"],
                   help="override the saved AI tool for this run (auto detects an installed CLI)")
    c.add_argument("--model", help="model name for the brain CLI, e.g. sonnet")
    c.add_argument("--section", help='only part of the stream, "1:00:00-2:30:00"')
    c.add_argument("--new-only", action="store_true",
                   help="only the part after the previous run (for live streams)")
    c.add_argument("--layout", choices=["auto", "stack", "crop", "blur"])
    c.add_argument("--cam", help="facecam box as fractions x,y,w,h (e.g. 0.75,0.0,0.25,0.3)")
    c.add_argument("--min", dest="min_len", type=int, help="shortest clip, seconds")
    c.add_argument("--max", dest="max_len", type=int, help="longest clip, seconds")
    c.add_argument("--language", help="speech language code, e.g. en, hi, es (default: detect)")
    c.add_argument("--parallel", type=int, default=2, help="streams processed at once")
    encoder = c.add_mutually_exclusive_group()
    encoder.add_argument("--fast", action="store_true", default=True,
                         help="use a working hardware encoder when available (default)")
    encoder.add_argument("--cpu", dest="fast", action="store_false", help="force CPU video encoding")
    c.add_argument("--repick", action="store_true", help="pick moments again (keeps downloads)")
    c.add_argument("--keep-audio", action="store_true", help="keep the stream audio afterwards")
    c.add_argument("--download-mode", choices=["auto", "sections", "full"],
                   help="download selected sections or one resumable video for all clips (default: auto)")

    sub.add_parser("doctor", help="check the install without making changes")
    sub.add_parser("update", help="check for updates and update Kinetiq")
    return p


def doctor():
    from . import brains, installation, produce, terminal as ui, updater
    from .common import MODELS
    from .paths import OUTPUT

    ui.console.rule("System check", style=ui.BLUE)
    ok = True
    def check(label, found, optional=False):
        state = "Ready" if found else "Optional" if optional else "Missing"
        ui.console.print(f"  {state:<11} {label}", style=ui.MINT if found else
                         ui.MUTED if optional else ui.RED)

    issue = ffmpeg_tools.check()
    check(issue or "ffmpeg with ass captions (libass) and ffprobe", not issue)
    ok &= not issue
    found = shutil.which("yt-dlp")
    check("yt-dlp", found)
    ok &= bool(found)
    js = shutil.which("deno") or shutil.which("node") or shutil.which("bun")
    check("JavaScript runtime for YouTube", js)
    packages_ready = not installation.missing_packages()
    models_ready = all(installation.model_ready(name) for name in ("tiny", "base"))
    check("Private Python environment and packages", packages_ready)
    check("Whisper models (tiny and base)", models_ready)
    ok &= packages_ready and models_ready
    ok &= bool(js)
    for b in brains.ORDER:
        check(f"{b} CLI", providers.executable(b), optional=True)
    check("Face model", (MODELS / "face_yunet.onnx").exists(), optional=True)
    preferred = providers.saved()
    if preferred and preferred not in providers.installed():
        ui.console.print(f"  {providers.NAMES[preferred]} unavailable. Choose Change model.", style=ui.GOLD)
    else:
        active_ai = preferred or brains.choose("auto")
        active_model = providers.saved_model(active_ai) or providers.configured_model(active_ai)
        suffix = f" ({active_model})" if active_model else ""
        ui.console.print(f"\n  Default AI  {active_ai}{suffix}  (sign-in not tested)")
    ui.console.print(f"  GPU         {ui.gpu()}")
    names = ", ".join(name.capitalize() for name in browsers.detected())
    ui.console.print(f"  Browsers    {names or 'No profiles detected'} (sign-in not tested)")
    if shutil.which("ffmpeg"):
        enc = produce.video_encoder(True)
        ui.console.print("  H.264       " + (enc + " selected automatically" if enc != "libx264"
                                           else "CPU · no hardware encoder passed the test"))
    ui.console.print(f"  Output      {OUTPUT}", style=ui.BLUE)
    info = updater.local_info()
    if info["version"]:
        sha = f" ({info['commit'][:7]})" if info["commit"] else ""
        ui.console.print(f"  Version     {info['version']}{sha}")
    try:
        up = updater.check(timeout=2.0)
        if up and up["available"]:
            ui.console.print(f"  Update      Available — run: {up['update_cmd']}", style=ui.GOLD)
    except Exception:  # noqa: BLE001
        pass
    if not ok:
        ui.console.print("  Run kinetiq setup for installation instructions.", style=ui.GOLD)
    return 0 if ok else 1


def main(argv, *, login_retry=False):
    opts = parser().parse_args(argv)
    opts.login_retry = login_retry
    from . import brains, discover, media, pipeline, produce, settings, terminal as ui
    from .common import DATA, Problem, cancelled, check_cancelled, keywords_for, need, say, tag

    started = time.monotonic()
    try:
        if opts.command == "doctor":
            return doctor()
        if opts.command == "update":
            from . import updater
            return updater.run_update()
        sources = [media.source(s) for s in getattr(opts, "urls", [])]
        if opts.command == "find" or opts.find or any(isinstance(s, str) for s in sources):
            need("yt-dlp", "Run setup first.")
        if opts.command == "clip":
            issue = ffmpeg_tools.check(repair=True)
            if issue:
                raise Problem(f"{issue.rstrip('.')}. Run kinetiq setup for help.")
        cfg = settings.load({
            "search_when": getattr(opts, "when", None), "clips": getattr(opts, "clips", None),
            "layout": getattr(opts, "layout", None), "min_len": getattr(opts, "min_len", None),
            "max_len": getattr(opts, "max_len", None), "language": getattr(opts, "language", None),
            "download_mode": getattr(opts, "download_mode", None)})
        words = keywords_for(opts.topic, opts.keywords)

        if opts.command == "find" or opts.find:
            if opts.command == "clip" and not opts.topic:
                raise Problem("--find needs a --topic")
            if not opts.topic and not opts.search:
                raise Problem("give a --topic (or --search words)")
            with ui.progress() as search:
                search.add_task("Finding streams", total=None, count="")
                found = discover.find(opts.topic, words, cfg, opts.count, opts.search, opts.cookies)
            if not found and not getattr(opts, "urls", None):
                raise Problem("nothing found. Try --when week, other --keywords, or add creators "
                              f"to {DATA / 'watchlist.txt'}")
            ui.streams(found)
            if opts.command == "find":
                return 0
            sources.extend(s["url"] for s in found)

        urls = list(dict.fromkeys(sources))
        if not urls:
            raise Problem("give one or more links, or use --find --topic \"...\"")
        opts.cam_box = None
        if opts.cam:
            try:
                opts.cam_box = tuple(float(v) for v in opts.cam.split(","))
                assert len(opts.cam_box) == 4
            except (ValueError, AssertionError):
                raise Problem("--cam needs four numbers: x,y,w,h") from None
        opts.brain_resolved = brains.choose(opts.brain)
        if not opts.model and opts.brain_resolved != "agent":
            opts.model = providers.saved_model(opts.brain_resolved)
        shown_model = opts.model or providers.configured_model(opts.brain_resolved)
        ai_label = f"{opts.brain_resolved} ({shown_model})" if shown_model else opts.brain_resolved
        ui.console.rule("Kinetiq  /  Processing", style=ui.BLUE)
        ui.console.print(f"  AI  {ai_label}   ·   Whisper  CPU   ·   "
                         f"Video  {produce.video_encoder(opts.fast)}", style=ui.MINT)
        ui.console.print(f"  GPU  {ui.gpu()}\n", style=ui.MUTED)

        results, waiting, failed = [], [], []

        def one(item):
            check_cancelled()
            number, url = item
            job = ui.StreamProgress(display, number)
            tag(job.label)
            local = copy(opts)
            try:
                try:
                    return pipeline.process(url, local, cfg, job)
                except brains.SignedOut as exc:
                    if opts.brain != "auto":
                        raise
                    say(f"{exc} Switching to agent mode.", "warn")
                    local.brain_resolved = "agent"
                    return pipeline.process(url, local, cfg, job)
            except brains.NeedAgent as need_more:
                waiting.extend(need_more.waiting)
            except Exception as exc:  # noqa: BLE001
                check_cancelled()
                failed.append((url, exc))
                say(f"{job.stage} failed for {url}\n  {exc or type(exc).__name__}", "bad")
            finally:
                job.close()
                tag("")
            return None

        with ui.progress() as display:
            if len(urls) == 1:
                # Keep Ctrl+C on the main thread for a single interactive job.
                result = one((1, urls[0]))
                results = [result] if result else []
            else:
                with ThreadPoolExecutor(max_workers=max(1, opts.parallel)) as pool:
                    try:
                        futures = [pool.submit(one, item) for item in enumerate(urls, 1)]
                        pending = set(futures)
                        while pending:
                            done, pending = wait(pending, timeout=0.25, return_when=FIRST_COMPLETED)
                            for future in done:
                                future.result()
                        results = [r for future in futures if (r := future.result())]
                    except KeyboardInterrupt:
                        cancelled.set()
                        raise

        if len(urls) == 1 and failed and isinstance(failed[0][1], (media.LoginRequired, media.LoginFailed)):
            return YOUTUBE_ACCESS_EXIT
        ui.summary(results, failed, waiting, time.monotonic() - started)
        if waiting:
            print("\nAGENT MODE: answer these transcript parts, then run the SAME command again.")
            print("For each prompt file, read it and write its JSON answer (just the array) to the")
            print("answer file next to it:\n")
            for q, a in waiting:
                print(f"  {q}\n    -> {a}")
            return AGENT_EXIT
        if failed and not results:
            return 1
        return 0
    except (Problem, browsers.LoginError) as exc:
        say(str(exc), "bad")
        return 1
    except KeyboardInterrupt:
        print("\nStopped. Run the same command again to resume.", file=sys.stderr)
        return 130
    finally:
        cancelled.clear()
