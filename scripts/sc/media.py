"""Verify video access, download audio, then fetch the selected clip sections."""

import json
import shutil
import tempfile
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

from . import transfer
from .common import Problem, probe, run, say

DIRECT_LIMIT = 200 * 1024 * 1024
MIN_HD = 720
VIDEO_ORDER = ("--format-sort-force", "-S", "res,fps,br")


def source(value):
    """Accept pasted paths (including Windows Copy as path) and web sources."""
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        value = value[1:-1]
    if not value:
        raise Problem("Enter a video URL or a local file path.")
    if "://" in value:
        return value
    path = Path(value).expanduser()
    if path.is_file():
        return path.resolve()
    if path.is_dir():
        raise Problem(f"Choose a video file, not a folder: {path}")
    if (path.is_absolute() or value.startswith((".", "~")) or "\\" in value
            or path.suffix.lower() in (".mp4", ".mkv", ".mov", ".webm", ".avi", ".m4v", ".ts", ".flv")):
        raise Problem(f"Local video not found: {path}")
    return value


def ytdlp_args(url, cookies=None):
    """Options every yt-dlp call for this URL needs."""
    args = ["--no-playlist", "--no-warnings"]
    youtube = "youtu" in url
    if youtube and not shutil.which("deno"):
        for runtime in ("node", "bun"):
            path = shutil.which(runtime)
            if path:
                args += ["--js-runtimes", f"{runtime}:{path}"]
                break
    if cookies:
        args += ["--cookies-from-browser", cookies]
    return args


class YouTubeAccess(Problem):
    """A single YouTube source can be retried interactively."""


def is_youtube(url):
    host = (urlsplit(url).hostname or "").lower()
    return host == "youtu.be" or host == "youtube.com" or host.endswith(".youtube.com")


def friendly(exc, url):
    """Turn common yt-dlp failures into the fix the user needs."""
    text = str(exc)
    low = text.lower()
    if is_youtube(url):
        if "cookie" in low and ("could not copy" in low or "locked" in low):
            # yt-dlp says "Chrome" even when it is reading another Chromium browser.
            return YouTubeAccess("The selected browser's cookies may be locked. Fully exit "
                                 "that browser, then retry with the same browser login.")
        if "not a bot" in low:
            return YouTubeAccess("YouTube requested a bot check. Open the video in your browser "
                                 "and complete any verification. Wait before retrying, or use "
                                 "--cookies with the browser you signed in to.")
        if "429" in low and ("http" in low or "too many requests" in low):
            return YouTubeAccess("YouTube is rate-limiting requests (HTTP 429). "
                                 "Wait before retrying or use a local video file.")
        if "confirm your age" in low or "age-restricted" in low or "age restricted" in low:
            return YouTubeAccess("YouTube requires age verification. Use --cookies with a browser "
                                 "signed in to an account that can watch this video.")
        if "sign in to confirm" in low or "login required" in low or "sign in to watch" in low:
            return YouTubeAccess("YouTube requires sign-in. Use --cookies with the browser "
                                 "where you can watch this video.")
        if "cookie" in low and any(s in low for s in ("could not", "failed", "decrypt")):
            return YouTubeAccess("yt-dlp could not use the selected browser's cookies. "
                                 "Try another signed-in browser or a local video file.")
    if "kick" in url and ("403" in text or "forbidden" in low):
        return Problem("Kick blocked the download. Run again with --cookies chrome.")
    if "subscriber" in low or "sub-only" in low or "only available to" in low:
        return Problem("This VOD is subscriber-only. Run again with --cookies <browser> from an "
                       "account that can watch it.")
    return exc if isinstance(exc, Problem) else Problem(text)


def _video_limits(resolution, max_height):
    # Some direct links only expose dimensions after download. ffprobe checks the result.
    limits = f"[height>=?{resolution}][width>=?{resolution}]"
    if max_height is not None:
        limits += f"[height<=?{max_height}]"
    return limits


def metadata(url, args, work, *, max_height=None):
    """Test the selected video on every run, even when the audio is already cached."""
    fmt = "bv*" + _video_limits(MIN_HD, max_height)
    try:
        # --check-formats makes a test download during format selection. Simulation
        # stops there, before yt-dlp would transfer the full video.
        with tempfile.TemporaryDirectory(dir=work, prefix="check-") as tmp:
            cmd = ["yt-dlp", *args, "--simulate", "-J", "--check-formats", "-f", fmt,
                   *VIDEO_ORDER, "--paths", f"temp:{tmp}", "--socket-timeout", "12",
                   "--extractor-retries", "1", url]
            full = json.loads(run(cmd, timeout=60))
    except Problem as exc:
        error = friendly(exc, url)
        if error is exc and "requested format is not available" in str(exc).lower():
            message = "No downloadable HD video found. Check access and the 720p minimum."
            if is_youtube(url):
                raise YouTubeAccess(message + " Try a signed-in browser or a local HD file.") from None
            raise Problem(message) from None
        raise error from None
    # Only the selected format was tested. Other advertised resolutions may be inaccessible.
    meta = {k: full.get(k) for k in ("title", "channel", "uploader", "duration", "live_status", "extractor_key")}
    width, height = full.get("width"), full.get("height")
    meta["video_sizes"] = [(width, height)] if width and height else []
    meta["name"] = meta.get("channel") or meta.get("uploader") or "creator"
    return meta


def hd_target(meta, max_height):
    """Lock all attempts to the best available resolution, including vertical videos."""
    sizes = meta.get("video_sizes") or []
    if not sizes:  # Some direct links expose dimensions only after download.
        return MIN_HD
    eligible = [min(w, h) for w, h in sizes if max_height is None or h <= max_height]
    target = max(eligible, default=0)
    if target < MIN_HD:
        best = max(min(w, h) for w, h in sizes)
        if best < MIN_HD:
            raise Problem(f"Only {best}p is available. Kinetiq requires at least 720p. "
                          "Use an HD source or a local video.")
        raise Problem("No HD format fits video_height. Set it to null for best quality.")
    return target


def _finished(folder, stem):
    return [p for p in folder.glob(stem + ".*")
            if not p.name.endswith((".part", ".ytdl", ".json", ".tmp")) and ".part-" not in p.name]


def _download(url, args, options, dest, label, progress, *, duration=None, timeout=180,
              limit=None, minimum=None, require_audio=True, resolution=MIN_HD):
    # Each attempt owns its partial files. Publish only a complete, usable result.
    with tempfile.TemporaryDirectory(dir=dest.parent, prefix="fetch-") as tmp:
        folder = Path(tmp)
        cmd = ["yt-dlp", *args, "--socket-timeout", "15", "--retries", "2",
               "--fragment-retries", "2", "--newline", "--progress", "--no-colors",
               "--progress-template", transfer.PROGRESS, *options, "-o", "source.%(ext)s", url]
        transfer.download(cmd, folder, label, progress, duration=duration, timeout=timeout, limit=limit)
        files = _finished(folder, "source")
        if len(files) != 1 or not files[0].stat().st_size:
            raise Problem("Download finished without a complete media file.")
        src = files[0]
        if limit and src.stat().st_size > limit:
            raise Problem("Direct download exceeded the size limit.")
        if minimum is not None:
            info = probe(src)
            if min(info["width"], info["height"]) < resolution:
                raise Problem(f"Received {info['width']}x{info['height']}, below the requested "
                              f"{resolution}p. Discarding this download.")
            if (not info["width"] or (require_audio and not info["has_audio"])
                    or info["duration"] + 0.5 < minimum):
                raise Problem("Downloaded video is incomplete or missing audio.")
        else:
            dest = dest.with_suffix(src.suffix)
        src.replace(dest)
        return dest


def audio(url, args, work, live=False, progress=None):
    """The full audio track is reused between runs unless the stream is live."""
    have = _finished(work, "audio")
    if have and not live:
        say(f"reusing downloaded audio ({have[0].stat().st_size / 1e6:.0f} MB)", "good")
        return have[0]
    say("downloading the audio track (video comes later, only for the clips)...", "step")
    extra = ["--live-from-start"] if live and "youtu" in url else []
    for attempt in range(2):
        try:
            path = _download(url, args, [*extra, "-f", "ba/b", "-N", "4"],
                             work / "audio", "Audio", progress, timeout=4 * 3600)
            break
        except Problem as exc:
            error = friendly(exc, url)
            if attempt or error is not exc:
                raise error from None
            say(f"{error}. Retrying audio once.", "warn")
    else:
        raise Problem("Audio download failed.")
    for old in have:
        if old != path:
            old.unlink(missing_ok=True)
    say(f"audio ready ({path.stat().st_size / 1e6:.0f} MB)", "good")
    return path


@lru_cache(maxsize=1)
def _range_args():
    """Bound HTTP reads during seeking on FFmpeg versions with request-size support."""
    try:
        help_text = run(["ffmpeg", "-hide_banner", "-h", "protocol=http"], timeout=5)
    except Problem:
        return []
    if "-initial_request_size" not in help_text or "-request_size" not in help_text:
        return []
    return ["--downloader-args", "ffmpeg_i:-seekable 1 -initial_request_size 524288 "
            "-request_size 4194304 -rw_timeout 15000000"]


def video_slice(url, args, start, end, dest: Path, max_height=None, *, progress=None, live=False,
                cached_audio=False, resolution=MIN_HD):
    """Return the media path and whether timestamps refer to the full video."""
    start = max(0, start)
    duration = end - start
    resolution = max(MIN_HD, resolution)
    reuse_audio = cached_audio and not live and is_youtube(url)
    if dest.is_file():
        try:
            info = probe(dest)
            if (min(info["width"], info["height"]) >= resolution
                    and (max_height is None or info["height"] <= max_height)
                    and (info["has_audio"] or reuse_audio) and info["duration"] + 0.5 >= duration):
                return dest, False
        except Problem:
            pass
    limits = _video_limits(resolution, max_height)
    best = f"bv*{limits}"
    section = [*VIDEO_ORDER, "--merge-output-format", "mp4", "--download-sections", f"*{start:.2f}-{end:.2f}",
               "--downloader-args", "ffmpeg_o:-progress pipe:1 -nostats"]
    if reuse_audio:
        # Seek over HTTPS in bounded ranges first. Then try segmented HLS at the same quality.
        attempts = [([*section, *_range_args()], f"{best}[protocol=https]/{best}"),
                    (section, f"{best}[protocol^=m3u8]/{best}")]
    else:
        fmt = f"{best}+ba/b{limits}"
        attempts = [(section, fmt), (section, fmt)]
    for attempt, (options, fmt) in enumerate(attempts, 1):
        try:
            part = _download(url, args, ["-f", fmt, *options], dest, f"Fetch HD {attempt}/2",
                             progress, duration=duration, minimum=duration,
                             require_audio=not reuse_audio, resolution=resolution)
            return part, False
        except Problem as exc:
            error = friendly(exc, url)
            if error is not exc or (attempt == 2 and live):
                raise error from None
            if attempt == 1:
                say(f"{error}. Retrying in HD without lowering resolution.", "warn")
            else:
                say(f"{error}. Trying a direct HD file for all clips (up to 200 MiB).", "warn")

    # Avoid FFmpeg's remote seek entirely. Only allow a single, bounded HTTP file.
    stream = best if reuse_audio else f"b{limits}"
    direct = f"{stream}[protocol=https]/{stream}[protocol=http]"
    try:
        full = _download(url, args, ["-f", direct, *VIDEO_ORDER, "--downloader", "native", "--max-filesize",
                                    str(DIRECT_LIMIT)], dest.parent / "direct.mp4", "Direct HD",
                         progress, timeout=300, limit=DIRECT_LIMIT, minimum=end,
                         require_audio=not reuse_audio, resolution=resolution)
        return full, True
    except Problem as exc:
        error = friendly(exc, url)
        if error is not exc:
            raise error from None
        raise Problem(f"Could not download {resolution}p or better. {exc}. "
                      "Retry later or use a local HD file.") from None
