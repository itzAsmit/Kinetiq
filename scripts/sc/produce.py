"""Build one finished clip: fetch its video, sync it to the stream audio, caption it,
frame it 9:16, put the title bar on, encode, and save a check image."""

import shutil
import subprocess
from functools import lru_cache
from pathlib import Path

import numpy as np

from . import ffmpeg_tools, frame, listen, media, subs, titlecard
from .common import Problem, decode, probe, run, say, slug

PAD = 5.0          # extra seconds fetched on each side; trimmed after syncing
ENV_RATE = 100     # envelope samples per second used for syncing


def _envelope(samples, rate=8000):
    hop = rate // ENV_RATE
    n = len(samples) // hop
    if not n:
        return np.zeros(0, np.float32)
    e = np.log(np.sqrt(np.mean(samples[: n * hop].reshape(n, hop) ** 2, axis=1)) + 1e-4)
    k = ENV_RATE                                   # remove the slow trend (1 s mean)
    trend = np.convolve(np.pad(e, k // 2, mode="edge"), np.ones(k) / k, mode="valid")[: len(e)]
    return (e - trend).astype(np.float32)


def sync(part, audio, guess, reach=25.0):
    """Stream time of the part's first frame, by matching its sound to the stream audio.
    Returns (seconds, confidence 0-1)."""
    probe_len = 20.0
    a = _envelope(decode(part, 8000, 0.5, probe_len))
    lo = max(0.0, guess + 0.5 - reach)
    b = _envelope(decode(audio, 8000, lo, probe_len + 2 * reach))
    if len(a) < ENV_RATE * 5 or len(b) <= len(a):
        return guess, 0.0
    a = (a - a.mean()) / (a.std() + 1e-6)
    win = np.lib.stride_tricks.sliding_window_view(b, len(a))
    mu, sd = win.mean(axis=1), win.std(axis=1) + 1e-6
    score = (win @ a - mu * a.sum()) / (len(a) * sd)
    k = int(np.argmax(score))
    return lo + k / ENV_RATE - 0.5, float(score[k])


@lru_cache(maxsize=2)
def video_encoder(fast=True):
    """libx264, or a hardware encoder that actually works on this machine when fast=True."""
    if not fast:
        return "libx264"
    for enc in ("h264_videotoolbox", "h264_nvenc", "h264_qsv", "h264_amf"):
        test = ["ffmpeg", "-v", "error", "-nostdin", "-f", "lavfi", "-i",
                "color=c=black:s=1080x1920:d=0.12", *_encode_args(enc, {}), "-f", "null", "-"]
        try:
            if subprocess.run(test, capture_output=True, timeout=6).returncode == 0:
                return enc
        except (OSError, subprocess.TimeoutExpired):
            continue
    return "libx264"


def _encode_args(enc, cfg):
    if enc == "libx264":
        return ["-c:v", "libx264", "-crf", str(cfg["crf"]), "-preset", cfg["x264_preset"],
                "-profile:v", "high", "-pix_fmt", "yuv420p"]
    return ["-c:v", enc, "-b:v", "10M", "-maxrate", "14M", "-bufsize", "20M", "-pix_fmt", "yuv420p"]


def _encode_with_retry(encode, enc, ctx):
    """Reuse prepared inputs and captions. Each fallback can run at most once."""
    retried_captions = False
    while True:
        binary = shutil.which("ffmpeg")
        try:
            encode(enc)
            return
        except Problem as exc:
            error = str(exc).lower()
            if ("no such filter" in error or "error parsing a filter" in error
                    or "error parsing filter" in error or "no option name near" in error):
                if retried_captions or not (".ass" in error or "ass=" in error or "'ass'" in error):
                    raise
                issue = ffmpeg_tools.check(repair=True)
                if issue:
                    raise Problem(issue) from exc
                if shutil.which("ffmpeg") == binary:
                    raise  # The active binary already supports captions.
                retried_captions = True
                say("Switched to FFmpeg with libass. Retrying this clip.", "warn")
            elif enc != "libx264":
                say(f"{enc} failed: {exc}. Retrying on CPU for this video.", "warn")
                ctx["fast"] = False
                enc = "libx264"
            else:
                raise


def check_image(clip, length, dest):
    """Three frames side by side, so a person (or an agent that can see images) can check
    the framing, the title and the captions without playing the video."""
    from PIL import Image
    shots = []
    for i, f in enumerate((0.2, 0.5, 0.8)):
        tmp = dest.with_name(dest.stem + f"_{i}.jpg")
        run(["ffmpeg", "-y", "-v", "error", "-nostdin", "-ss", f"{length * f:.2f}", "-i", str(clip),
             "-frames:v", "1", "-vf", "scale=360:-2", str(tmp)])
        with Image.open(tmp) as im:
            shots.append(im.convert("RGB"))
        tmp.unlink(missing_ok=True)
    sheet = Image.new("RGB", (sum(s.width for s in shots) + 20, shots[0].height), (20, 20, 20))
    x = 0
    for s in shots:
        sheet.paste(s, (x, 0))
        x += s.width + 10
    sheet.save(dest, quality=85)
    return dest


def make(index, pick, ctx, cfg, memory):
    """ctx: url, args, audio, work, outdir, language, fast, cam. Returns the clip record."""
    start, end = pick["start"], pick["end"]
    length = end - start
    name = f"{index:02d}_{slug(pick.get('title') or pick.get('type'), 48)}"
    say(f"clip {index}: {pick.get('title') or pick.get('type')}  ({length:.0f}s at "
        f"{int(start // 3600)}:{int(start // 60 % 60):02d}:{int(start % 60):02d})", "step")
    clips_dir = ctx["work"] / "clips"
    clips_dir.mkdir(exist_ok=True)
    local = isinstance(ctx["url"], Path)
    if local or "direct" in ctx:
        part = ctx["url"] if local else ctx["direct"]
    else:
        ctx["detail"]("Fetch video")
        first, last = max(0, start - PAD), min(ctx["total"], end + PAD)
        part, direct = ctx["fetch"](
            media.video_slice, first, last, clips_dir / f"slice_{first:.2f}_{last:.2f}.mp4",
            cfg["video_height"], progress=ctx["transfer"], live=ctx["live"],
            cached_audio=ctx["audio"].is_file(), resolution=ctx["resolution"], plan=ctx["plan"])
        ctx["downloads"].add(part)
        if direct:
            ctx["direct"] = part
    info = probe(part)
    separate_audio = not info["has_audio"] and not local
    if not local:
        say(f"HD source · {info['width']}x{info['height']} · {info['fps']:.2f} fps", "good")
    if local or "direct" in ctx:
        offset, conf = start, 1.0
    elif separate_audio:
        # Video starts at the padded section. Cached audio uses the original timeline.
        offset, conf = min(PAD, start), 1.0
    else:
        ctx["detail"]("Audio sync")
        at, conf = sync(part, ctx["audio"], max(0, start - PAD))
        offset = start - at if conf >= 0.45 else min(PAD, max(0.0, start))
    offset = min(max(0.0, offset), max(0.0, info["duration"] - length))
    if conf < 0.45:
        say(f"  weak sound match ({conf:.2f}); using the requested times, may be off by ~1 s", "warn")

    ctx["detail"]("Captions")
    sound, audio_offset = (ctx["audio"], start) if separate_audio else (part, offset)
    block = int(start // (cfg["block_minutes"] * 60))
    language = ctx["language"]
    if not language and ctx.get("languages", {}).get(block) == "hi":
        language = "hi"
    samples = decode(sound, 16000, audio_offset, length)
    words = listen.caption_words(samples, language, cfg, ctx["detail"])
    ass = subs.write(words, length, clips_dir / f"{name}.ass", cfg)
    ctx["detail"]("Framing")
    graph, look, seam = frame.plan(part, offset, length, info, cfg, memory, ctx.get("cam"))

    inputs = ["-ss", f"{offset:.3f}", "-t", f"{length:.3f}", "-i", str(part)]
    if separate_audio:
        inputs += ["-ss", f"{start:.3f}", "-t", f"{length:.3f}", "-i", str(sound)]
    audio_index = int(separate_audio)
    chain = f"{graph};[framed]ass={ass.name}[subbed]"
    out_label = "subbed"
    title = pick.get("title")
    if title:
        try:
            png, _, th = titlecard.render(title, cfg, clips_dir / f"{name}.title.png")
            y = int(seam - th / 2) if seam else int(cfg["height"] * cfg["title_top"])
            inputs += ["-i", str(png)]
            chain += f";[subbed][{audio_index + 1}:v]overlay=(W-w)/2:{max(0, y)}[titled]"
            out_label = "titled"
        except (OSError, ValueError) as exc:
            say(f"  title bar skipped ({exc})", "warn")
    if cfg["loudness"] is not None:
        chain += f";[{audio_index}:a]loudnorm=I={cfg['loudness']}:TP=-1.5:LRA=11,aresample=48000[aud]"
    else:
        chain += f";[{audio_index}:a]aresample=48000[aud]"

    ctx["outdir"].mkdir(parents=True, exist_ok=True)
    dest = ctx["outdir"] / f"{name}.mp4"

    def encode(enc):
        ctx["detail"](f"Encoding · {enc}")
        run(["ffmpeg", "-y", "-v", "error", "-nostdin", *inputs, "-filter_complex", chain,
             "-map", f"[{out_label}]", "-map", "[aud]", *_encode_args(enc, cfg),
             "-r", f"{min(60.0, info['fps']):.3f}", "-c:a", "aac", "-b:a", f"{cfg['audio_kbps']}k",
             "-movflags", "+faststart", dest.name], timeout=3600, cwd=str(clips_dir))

    _encode_with_retry(encode, video_encoder(ctx.get("fast", True)), ctx)
    # ffmpeg ran inside clips_dir (so the .ass path needs no escaping); move the result out
    produced = clips_dir / dest.name
    produced.replace(dest)
    ctx["detail"]("Preview")
    checks = ctx["outdir"] / "checks"
    checks.mkdir(exist_ok=True)
    try:
        check_image(dest, length, checks / f"{name}.jpg")
    except Problem:
        pass
    say(f"  saved {dest.name} ({look})", "good")
    return {"file": dest.name, "type": pick.get("type"), "title": title,
            "caption": pick.get("caption"), "hashtags": pick.get("hashtags", []),
            "score": pick.get("score"), "why": pick.get("why"), "look": look,
            "start": round(start, 1), "end": round(end, 1), "seconds": round(length, 1),
            "sync": round(conf, 2), "source_width": info["width"], "source_height": info["height"]}
