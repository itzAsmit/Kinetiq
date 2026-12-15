"""Everything that happens to one stream, start to finish."""

import datetime
import hashlib
from pathlib import Path

from . import browsers, highlights, listen, media, produce
from .common import CACHE, Problem, Stopwatch, check_cancelled, clock, human, parse_clock, probe, read_json, say, slug, tag, write_json
from .paths import OUTPUT, video_folder


def work_dir(url):
    key = hashlib.sha1(url.strip().encode()).hexdigest()[:10]
    tail = slug(url.split("://")[-1], 40)
    path = CACHE / f"{tail}_{key}"
    path.mkdir(parents=True, exist_ok=True)
    return path


def section_bounds(opts, total, work):
    lo, hi = 0.0, total
    if opts.section:
        a, _, b = opts.section.replace(" ", "").lstrip("*").partition("-")
        lo = parse_clock(a) if a else 0.0
        hi = min(parse_clock(b), total) if b else total
    elif opts.new_only:
        done = (read_json(work / "progress.json") or {}).get("done_until", 0.0)
        lo = max(0.0, done - 60)
    if hi - lo < 60:
        raise RuntimeError(f"nothing new to clip ({clock(lo)}-{clock(hi)} is under a minute)")
    return lo, hi


def clip_count_note(requested, picks, saved):
    """Explain selection and rendering shortfalls separately for each video."""
    if saved >= requested:
        return ""
    selected = len(picks)
    note = f"Saved {saved} of {requested} requested clips."
    if selected < requested:
        if picks[0]["score"] is None:
            note += " No highlights were ranked, so Kinetiq used the section with the most speech."
        elif selected == 1:
            note += " Only 1 moment qualified as a highlight."
        else:
            note += f" Only {selected} moments qualified as highlights."
    if selected > saved:
        missed = selected - saved
        note += f" {missed} selected clip{'s' if missed != 1 else ''} could not be rendered."
    return note


def process(url, opts, cfg, job):
    local = isinstance(url, Path)
    job.begin("1/5  Check file" if local else "1/5  Check video download")
    youtube = not local and media.is_youtube(url)
    try:
        with browsers.job_login(None if local else opts.cookies, youtube=youtube) as login:
            return _process(url, opts, cfg, job, login)
    except browsers.LoginError as exc:
        raise (media.YouTubeAccess if youtube else Problem)(str(exc)) from None


def _process(url, opts, cfg, job, login):
    watch = Stopwatch()
    local = isinstance(url, Path)
    with watch.lap("check video"):
        if local:
            stat = url.stat()
            work = work_dir(f"local:{url}:{stat.st_size}:{stat.st_mtime_ns}")
            info = probe(url)
            if not info["width"] or not info["has_audio"]:
                raise Problem("Local clipping needs a video with an audio track for transcription.")
            meta = {"name": "Local video", "title": url.stem, "duration": info["duration"]}
            args = []
        else:
            args = media.ytdlp_args(url, login)
            work = work_dir(url)
            meta = media.metadata(url, args, work, max_height=cfg["video_height"])
            resolution = media.hd_target(meta, cfg["video_height"])
            if meta.get("video_sizes"):
                say(f"Video download verified · {resolution}p", "good")
            else:
                say("Video download verified · resolution will be checked at render", "good")
    tag(meta["name"][:18])
    job.label = meta["name"][:16]
    live = meta.get("live_status") == "is_live"
    if live:
        say("this stream is live: clipping what has been streamed so far", "warn")
        if cfg["download_mode"] == "full":
            say("Live streams use section downloads.", "warn")

    job.begin("2/5  Audio")
    combined = False
    with watch.lap("read audio" if local else "download audio"):
        if local:
            audio = url
            total = meta["duration"]
            say("Reading audio and video directly from the local file.", "good")
        else:
            audio = media.audio(url, args, work, live=live, progress=job.transfer,
                                max_height=cfg["video_height"])
            info = probe(audio)
            total = info["duration"] or float(meta.get("duration") or 0)
            # A direct link may only offer a combined audio/video file.
            if not live and info.get("width") and info.get("has_audio"):
                if resolution is None:
                    resolution = media.hd_target({"video_sizes": [(info["width"], info["height"])]},
                                                 cfg["video_height"])
                combined = min(info["width"], info["height"]) == resolution
    lo, hi = section_bounds(opts, total, work)
    say(f"{meta['title'][:70]}  ({human(total)}"
        + (f", clipping {clock(lo)}-{clock(hi)})" if (lo, hi) != (0.0, total) else ")"), "good")

    job.begin("3/5  Transcribe")
    with watch.lap("listen"):
        heard = listen.scan(audio, total, lo, hi, work, cfg, live=live, progress=job.update)
        spike_db = listen.spikes(heard["volume"])
        chat = None if local else listen.chat_speed(url, args, work, meta, cfg)

    video = {"title": meta["title"], "name": meta["name"], "url": url.name if local else url,
             "topic": opts.topic or "this video", "focus": opts.focus}
    job.begin("4/5  Rank")
    with watch.lap("pick"):
        # Local agent answers should not replace results from the selected CLI.
        ranking = work / "agent" if local and opts.brain_resolved == "agent" else work
        ranking.mkdir(exist_ok=True)
        picks = highlights.pick(heard, spike_db, chat, lo, hi, ranking, cfg, video,
                                opts.brain_resolved, opts.model, redo=opts.repick, progress=job.update)

    outdir = video_folder(OUTPUT, meta["title"])
    memory = read_json(work / "cam.json", {}) or {}
    coverage = sum(p["end"] - p["start"] for p in picks) / total
    plan = media.DownloadPlan("sections" if live else cfg["download_mode"], total,
                              meta.get("video_bytes") or 0, coverage)
    ctx = {"url": url, "args": args, "audio": audio, "work": work, "outdir": outdir,
           "plan": plan, "downloads": set(),
           "language": cfg["language"], "fast": opts.fast, "cam": opts.cam_box,
           "detail": job.detail, "transfer": job.transfer, "live": live, "total": total,
           "languages": heard.get("languages", {}), "resolution": None if local else resolution}
    if combined:
        say("The audio download includes the video. Reusing it for all clips.", "good")
        ctx["direct"] = audio
    made = []
    job.begin("5/5  Render")
    job.update(0, len(picks))
    with watch.lap("make clips"):
        for i, pick in enumerate(picks, 1):
            check_cancelled()
            try:
                made.append(produce.make(i, pick, ctx, cfg, memory))
            except media.YouTubeAccess as exc:
                if not made:
                    raise
                say(str(exc), "bad")
                break
            except Exception as exc:  # noqa: BLE001 - one bad clip must not stop the rest
                check_cancelled()
                say(f"clip {i} failed: {exc}", "bad")
                if plan.mode == "full" and plan.tried_full and "direct" not in ctx:
                    break
            finally:
                job.end_transfer()
            job.update(i, len(picks))
    write_json(work / "cam.json", memory)
    if not made:
        raise Problem("All renders failed. Check the clip errors above and retry with the same link.")

    summary = (f"{human(hi - lo)} of stream -> {len(made)} clip(s) in {human(watch.total())} ("
               + ", ".join(f"{k} {human(v)}" for k, v in watch.parts.items()) + ")")
    note = clip_count_note(cfg["clips"], picks, len(made))
    if note:
        summary += "\n\n" + note
    posting_sheet(outdir, video, made, summary, lo, hi)
    write_json(work / "progress.json", {"done_until": hi, "at": datetime.datetime.now().isoformat()})
    if len(made) == len(picks):
        for path in ctx["downloads"]:
            path.unlink(missing_ok=True)
        if not local and not opts.keep_audio and not live:
            audio.unlink(missing_ok=True)
    return {"name": meta["name"], "title": meta["title"], "outdir": outdir, "clips": made,
            "summary": summary, "clip_note": note, "times": watch.parts, "elapsed": watch.total(),
            "covered": hi - lo, "missed": len(picks) - len(made)}


def posting_sheet(outdir, video, clips, summary, lo, hi):
    lines = [f"# {video['name']}: {video['title']}", "",
             f"Source: {video['url']}  ",
             f"Covered: {clock(lo)} to {clock(hi)}  ",
             summary, "",
             "Watch every clip before posting. Only clip creators who allow it "
             "(many run paid clipping programs).", ""]
    for c in clips:
        score = "Unranked" if c["score"] is None else f"score {c['score']}"
        lines += [f"## {c['file']}", "",
                  f"**{c['title'] or ''}**  ",
                  f"{c['type']} · {c['seconds']:.0f}s · {score} · from {clock(c['start'])} "
                  f"· look: {c['look']}", "",
                  "Caption to paste:", "", "```", (c.get("caption") or "") + "\n"
                  + " ".join(c.get("hashtags") or []), "```", "",
                  f"_Why it should work: {c.get('why') or ''}_", "", "---", ""]
    (outdir / "POSTING.md").write_text("\n".join(lines), encoding="utf-8")
    write_json(outdir / "clips.json", {"source": video, "covered": [lo, hi], "clips": clips})
