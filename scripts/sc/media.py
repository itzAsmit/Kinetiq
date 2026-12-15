"""Verify video access, download audio, then fetch the selected clip sections."""

import json
import shutil
import tempfile
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

from . import browsers, transfer
from .common import Problem, probe, run, say

SMALL_VIDEO = 200 * 1024 * 1024
DIRECT_LIMIT = 2 * 1024 ** 3
HD = (1080, 720)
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
    args = ["--ignore-config", "--no-playlist", "--no-warnings"]
    youtube = "youtu" in url
    if youtube and not shutil.which("deno"):
        for runtime in ("node", "bun"):
            path = shutil.which(runtime)
            if path:
                args += ["--js-runtimes", f"{runtime}:{path}"]
                break
    if isinstance(cookies, Path):
        args += ["--cookies", str(cookies)]
    elif cookies:
        args += ["--cookies-from-browser", cookies]
    return args


class YouTubeAccess(Problem):
    """Stop this source without repeating the same failure for each clip."""


class LoginRequired(YouTubeAccess):
    """YouTube rejected the guest request and a login may help."""


class LoginFailed(YouTubeAccess):
    """The selected login was unusable. Offer another one interactively."""


def is_youtube(url):
    host = (urlsplit(url).hostname or "").lower()
    return host == "youtu.be" or host == "youtube.com" or host.endswith(".youtube.com")


@contextmanager
def download_session(url, cookies=None, *, login_retry=False):
    """Try YouTube anonymously. Retry only the blocked operation with the chosen login."""
    youtube = is_youtube(url)
    args = ytdlp_args(url)
    with ExitStack() as stack:
        def sign_in():
            nonlocal args, cookies
            try:
                login = stack.enter_context(browsers.job_login(cookies, youtube=youtube))
            except browsers.LoginError as exc:
                raise (LoginFailed if youtube else Problem)(str(exc)) from None
            args = ytdlp_args(url, login)
            cookies = None  # Only one login attempt per session.

        def fetch(operation, *pos, **kwargs):
            try:
                return operation(url, args, *pos, **kwargs)
            except LoginRequired:
                if not cookies:
                    raise
            say("YouTube blocked anonymous access. Retrying with the selected login.", "step")
            sign_in()
            return operation(url, args, *pos, **kwargs)

        # The interactive menu has already tried this video anonymously.
        if cookies and (login_retry or not youtube):
            sign_in()
        yield fetch


def friendly(exc, url):
    """Turn common yt-dlp failures into the fix the user needs."""
    text = str(exc)
    low = text.lower()
    if is_youtube(url):
        if "cookie" in low and ("could not copy" in low or "locked" in low):
            # yt-dlp says "Chrome" even when it is reading another Chromium browser.
            return LoginFailed("The selected browser's cookies may be locked. Fully exit "
                               "that browser, then retry with the same browser login.")
        if "429" in low and ("http" in low or "too many requests" in low):
            return YouTubeAccess("YouTube is rate-limiting requests (HTTP 429). "
                                 "Wait before retrying or use a local video file.")
        if "not a bot" in low:
            return LoginRequired("YouTube requested a bot check. Open the video in your browser "
                                 "and complete any verification. Wait before retrying, or use "
                                 "--cookies with your signed-in browser or --cookies-file PATH.")
        if "confirm your age" in low or "age-restricted" in low or "age restricted" in low:
            return LoginRequired("YouTube requires age verification. Use --cookies with a browser "
                                 "signed in to an account that can watch this video.")
        if any(s in low for s in ("sign in to confirm", "login required", "sign in to watch",
                                  "private video", "members-only", "join this channel")):
            return LoginRequired("YouTube requires sign-in. Use --cookies with the browser "
                                 "where you can watch this video.")
        if any(s in low for s in ("http error 401", "http error 403", "http 401", "http 403")):
            return LoginRequired("YouTube rejected the download. Try a signed-in profile or a local file.")
        if "cookie" in low and any(s in low for s in ("could not", "failed", "decrypt")):
            return LoginFailed("yt-dlp could not use the selected browser's cookies. "
                               "Try another signed-in browser or a local video file.")
    if "kick" in url and ("403" in text or "forbidden" in low):
        return Problem("Kick blocked the download. Run again with --cookies chrome.")
    if "subscriber" in low or "sub-only" in low or "only available to" in low:
        return Problem("This VOD is subscriber-only. Run again with --cookies <browser> from an "
                       "account that can watch it.")
    return exc if isinstance(exc, Problem) else Problem(text)


def _qualities(max_height):
    return tuple(r for r in HD if max_height is None or r <= max_height)


def _formats(stream, qualities, protocol="", *, audio=False, unknown=False):
    """Match the short edge exactly, for landscape and portrait recordings."""
    choices = []
    for r in qualities:
        for limits in (f"[height={r}][width>=?{r}]", f"[width={r}][height>?{r}]"):
            video = f"{stream}{limits}{protocol}"
            choices.append(f"{video}+ba" if audio else video)
    if unknown:
        # A direct file may have neither dimension until ffprobe inspects it.
        video = f"{stream}[height<=?0][width<=?0]{protocol}"
        choices.append(f"{video}+ba" if audio else video)
    return "/".join(choices)


def metadata(url, args, work, *, max_height=None):
    """Test the selected video on every run, even when the audio is already cached."""
    fmt = _formats("bv*", _qualities(max_height), unknown=not is_youtube(url))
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
            message = "No downloadable 1080p or 720p video found."
            if is_youtube(url):
                raise YouTubeAccess(message + " Try a local HD file.") from None
            raise Problem(message) from None
        raise error from None
    # Only the selected format was tested. Other advertised resolutions may be inaccessible.
    meta = {k: full.get(k) for k in ("title", "channel", "uploader", "duration", "live_status", "extractor_key")}
    meta["video_bytes"] = full.get("filesize") or full.get("filesize_approx")
    width, height = full.get("width"), full.get("height")
    meta["video_sizes"] = [(width, height)] if width and height else []
    meta["name"] = meta.get("channel") or meta.get("uploader") or "creator"
    return meta


def hd_target(meta, max_height):
    """Use 720p only if no matching 1080p stream is available."""
    sizes = meta.get("video_sizes") or []
    if not sizes:  # Some direct links expose dimensions only after download.
        return None
    available = {min(w, h) for w, h in sizes}
    for quality in _qualities(max_height):
        if quality in available:
            return quality
    raise Problem(f"Only {max(available)}p found. Kinetiq downloads 1080p or 720p. "
                  "Use a matching source or a local video.")


def _finished(folder, stem):
    return [p for p in folder.glob(stem + ".*")
            if not p.name.endswith((".part", ".ytdl", ".json", ".tmp")) and ".part-" not in p.name]


def _resume_folder(dest):
    return dest.parent / (".resume-" + dest.name)


def _validate(info, minimum, qualities, require_audio):
    if min(info["width"], info["height"]) not in qualities:
        wanted = " or ".join(f"{q}p" for q in qualities)
        raise Problem(f"Received {info['width']}x{info['height']}. Expected {wanted}.")
    if (require_audio and not info["has_audio"]) or info["duration"] + 0.5 < minimum:
        raise Problem("Downloaded video is incomplete or missing audio.")


def _download(url, args, options, dest, label, progress, *, duration=None, resume=False,
              limit=None, minimum=None, require_audio=True, qualities=HD):
    # Native downloads can safely continue matching format IDs. FFmpeg sections
    # must start fresh because a partial container is not a byte range of the source.
    with tempfile.TemporaryDirectory(dir=dest.parent, prefix="fetch-") as tmp:
        folder = Path(tmp)
        output = "source.%(format_id)s.%(ext)s" if resume else "source.%(ext)s"
        cmd = ["yt-dlp", *args, "--socket-timeout", "15", "--retries", "2",
               "--fragment-retries", "2", "--newline", "--progress", "--no-colors",
               "--progress-template", transfer.PROGRESS, *options, "-o", output, url]
        saved = _resume_folder(dest) if resume else None
        if saved:
            # Keep partials in place even on a hard stop. yt-dlp moves only
            # finished files into our temporary validation directory.
            if any(saved.glob("source.*.part")):
                say(f"Resuming {label} if the same format is available.", "step")
            cmd[1:1] = ["--paths", f"temp:{saved.resolve()}"]
        transfer.download(cmd, folder, label, progress, duration=duration, limit=limit,
                          partial_dir=saved)
        files = _finished(folder, "source")
        if len(files) != 1 or not files[0].stat().st_size:
            raise Problem("Download finished without a complete media file.")
        src = files[0]
        if limit and src.stat().st_size > limit:
            raise Problem("Direct download exceeded the size limit.")
        if minimum is not None:
            _validate(probe(src), minimum, qualities, require_audio)
        else:
            dest = dest.with_suffix(src.suffix)
        src.replace(dest)
        if saved and saved.is_dir():
            # A previously selected format might have left a partial behind.
            for part in saved.glob("source.*"):
                if part.name.endswith((".part", ".ytdl")) or ".part-" in part.name:
                    part.unlink(missing_ok=True)
            if not any(saved.iterdir()):
                saved.rmdir()
        return dest


def audio(url, args, work, live=False, progress=None, max_height=None):
    """The full audio track is reused between runs unless the stream is live."""
    have = _finished(work, "audio")
    if have and not live:
        say(f"reusing downloaded audio ({have[0].stat().st_size / 1e6:.0f} MB)", "good")
        return have[0]
    say("downloading the audio track...", "step")
    extra = ["--live-from-start"] if live and "youtu" in url else []
    fallback = _formats("b", _qualities(max_height), unknown=not is_youtube(url))
    if not live:
        extra.append("--continue")
    for attempt in range(2):
        try:
            path = _download(url, args, [*extra, "-f", f"ba/{fallback}", "-N", "4"],
                             work / "audio", "Audio", progress, resume=not live)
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


@dataclass
class DownloadPlan:
    """One decision per recording, shared by all of its clips."""
    mode: str = "auto"
    total: float = 0
    video_bytes: int = 0
    coverage: float = 0
    tried_full: bool = False
    fallback_720: bool = False

    def prefer_full(self, path):
        if self.mode == "full":
            return True
        if self.mode == "sections" or self.tried_full:
            return False
        return (any(_resume_folder(path).glob("source.*.part")) or 0 < self.video_bytes <= SMALL_VIDEO
                or (self.coverage >= 1 / 3 and 0 < self.video_bytes <= DIRECT_LIMIT))


def _usable(path, minimum, qualities, require_audio):
    if path.is_file():
        try:
            _validate(probe(path), minimum, qualities, require_audio)
            return True
        except Problem:
            pass
    return False


def _whole_video(url, args, path, plan, minimum, progress, qualities, reuse_audio):
    plan.tried_full = True
    stream = "bv*" if reuse_audio else "b"
    direct = _formats(stream, qualities, "[protocol^=http]", unknown=not is_youtube(url))
    if plan.mode == "full":
        direct += "/" + _formats(stream, qualities, "[protocol^=m3u8]")
    options = ["-f", direct, *VIDEO_ORDER, "--downloader", "native", "--continue",
               "--abort-on-unavailable-fragments"]
    limit = None if plan.mode == "full" else DIRECT_LIMIT
    if limit:
        options += ["--max-filesize", str(limit)]
    say("Downloading one video for all clips" + (" (up to 2 GiB)." if limit else "."), "step")
    try:
        return _download(url, args, options, path, "Full video", progress, resume=True,
                         limit=limit, minimum=minimum, require_audio=not reuse_audio,
                         qualities=qualities)
    except Problem as exc:
        error = friendly(exc, url)
        if isinstance(error, LoginRequired):
            plan.tried_full = False
        raise error from None


def video_slice(url, args, start, end, dest: Path, max_height=None, *, progress=None, live=False,
                cached_audio=False, resolution=None, plan=None):
    """Return the media path and whether timestamps refer to the full video."""
    plan = plan or DownloadPlan()
    if plan.fallback_720:
        resolution = 720
    try:
        return _fetch_video(url, args, start, end, dest, max_height, progress, live,
                            cached_audio, resolution, plan)
    except Problem as exc:
        # A format can disappear while Whisper is running. A transport error,
        # locked profile or size limit is never a reason to lower the quality.
        if (resolution != 1080 or isinstance(exc, YouTubeAccess)
                or "requested format is not available" not in str(exc).lower()):
            raise
        fresh = metadata(url, args, dest.parent, max_height=max_height)
        if hd_target(fresh, max_height) != 720:
            raise
        say("1080p is no longer available. Using verified 720p.", "warn")
        plan.fallback_720 = True
        plan.tried_full = False
        plan.video_bytes = fresh.get("video_bytes") or 0
        return _fetch_video(url, args, start, end, dest, max_height, progress, live,
                            cached_audio, 720, plan)


def _fetch_video(url, args, start, end, dest, max_height, progress, live, cached_audio, resolution, plan):
    start = max(0, start)
    duration = end - start
    qualities = _qualities(max_height)
    if resolution is not None:
        if resolution not in qualities:
            raise Problem("Unsupported download resolution. Choose 1080p or 720p.")
        qualities = (resolution,)
    reuse_audio = cached_audio and not live and is_youtube(url)
    full = dest.parent / f"direct-{qualities[0]}.mp4"
    minimum = max(end, plan.total)
    allow_full = not live and plan.mode != "sections"
    if allow_full and _usable(full, minimum, qualities, not reuse_audio):
        say("Reusing the downloaded video for all clips.", "good")
        return full, True
    if plan.mode != "full" and _usable(dest, duration, qualities, not reuse_audio):
        return dest, False
    if allow_full and plan.prefer_full(full):
        try:
            return _whole_video(url, args, full, plan, minimum, progress, qualities, reuse_audio), True
        except YouTubeAccess:
            raise
        except Problem as exc:
            if plan.mode == "full":
                raise
            say(f"{exc}. Trying just the selected sections.", "warn")

    section = [*VIDEO_ORDER, "--merge-output-format", "mp4", "--download-sections", f"*{start:.2f}-{end:.2f}",
               "--downloader-args", "ffmpeg_o:-progress pipe:1 -nostats"]
    if reuse_audio:
        # Seek over HTTPS in bounded ranges first. Then try segmented HLS at the same quality.
        best = _formats("bv*", qualities)
        attempts = [([*section, *_range_args()], _formats("bv*", qualities, "[protocol=https]") + "/" + best),
                    (section, _formats("bv*", qualities, "[protocol^=m3u8]") + "/" + best)]
    else:
        fmt = (_formats("bv", qualities, audio=True) + "/" +
               _formats("b", qualities, unknown=not is_youtube(url)))
        attempts = [(section, fmt), (section, fmt)]
    for attempt, (options, fmt) in enumerate(attempts, 1):
        try:
            part = _download(url, args, ["-f", fmt, *options], dest, f"Fetch HD {attempt}/2",
                             progress, duration=duration, minimum=duration,
                             require_audio=not reuse_audio, qualities=qualities)
            return part, False
        except Problem as exc:
            error = friendly(exc, url)
            if error is not exc or (attempt == 2 and (not allow_full or plan.tried_full)):
                raise error from None
            if attempt == 1:
                say(f"{error}. Retrying the same resolution.", "warn")
            else:
                say(f"{error}. Switching to one resumable download.", "warn")
    return _whole_video(url, args, full, plan, minimum, progress, qualities, reuse_audio), True
