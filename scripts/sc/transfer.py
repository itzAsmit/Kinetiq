"""Monitor yt-dlp bytes and FFmpeg section timestamps without blocking on a quiet pipe."""

import os
import re
import signal
import subprocess
import time
from collections import deque
from pathlib import Path

from .common import Problem, check_cancelled, redact_urls

IDLE_SECONDS = 45
PROGRESS = "download:FN %(progress.downloaded_bytes)s %(progress.total_bytes)s %(progress.total_bytes_estimate)s"


class Meter:
    def __init__(self, duration=None):
        self.duration = duration
        self.size = self.total = self.seconds = 0
        self.resumed = 0
        self.started = self.changed = time.monotonic()
        self.errors = deque(maxlen=6)

    def feed(self, line):
        # Native downloads report bytes. FFmpeg reports media time and muxed size.
        before = self.size, self.seconds
        if line.startswith("FN "):
            fields = line.split()[1:]
            if fields and fields[0].isdigit():
                size = int(fields[0])
                self.size = max(self.size, size)
                self.resumed = min(self.resumed, size)
                self.total = next((int(n) for n in fields[1:] if n.isdigit()), self.total)
        elif line.startswith("out_time_us=") and line[12:].isdigit():
            self.seconds = max(self.seconds, int(line[12:]) / 1e6)
        elif line.startswith("total_size=") and line[11:].isdigit():
            self.size = max(self.size, int(line[11:]))
        elif line and not re.match(r"^\w+=", line):
            check_cancelled(detail=line)
            self.errors.append(redact_urls(line)[:300])
        if before != (self.size, self.seconds):
            self.changed = time.monotonic()

    def status(self, label, now):
        fraction = None
        if self.duration and self.seconds:
            fraction = self.seconds / self.duration
        elif self.total:
            fraction = self.size / self.total
        elapsed = max(1.0, now - self.started)
        if self.size:
            mb = self.size / 1e6
            rate = (self.size - self.resumed) / 1e6 / elapsed
            label += f" · {mb:.1f} MB · {rate:.2f} MB/s"
        if now - self.changed >= 3 or not (self.size or self.seconds):
            label += f" · waiting {int(now - self.changed)}/{IDLE_SECONDS}s"
        return label, min(0.99, fraction) if fraction is not None else None

    def check_files(self, folder, existing=None):
        # Some live/fragment downloaders buffer progress lines despite --newline.
        for path in folder.glob("source.*"):
            try:
                size = path.stat().st_size
            except FileNotFoundError:  # yt-dlp just renamed its .part file
                continue
            if existing and size == existing.get(path):
                continue
            if size > self.size:
                self.size = size
                self.changed = time.monotonic()


def _stop(proc):
    """Stop only this attempt, including the FFmpeg child that owns the partial file."""
    if proc.poll() is not None:
        return
    if os.name == "nt":
        try:
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                           capture_output=True, timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            pass
        if proc.poll() is None:
            proc.kill()
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    proc.wait(timeout=10)


def download(cmd, folder: Path, label, progress, *, duration=None, limit=None, partial_dir=None):
    """Stop stalled downloads. A growing file can take as long as it needs."""
    check_cancelled()
    meter = Meter(duration)
    partial_dir = partial_dir or folder
    existing = {p: p.stat().st_size for p in partial_dir.glob("source.*.part")}
    if len(existing) == 1:
        meter.resumed = next(iter(existing.values()))
    log = folder / "transfer.log"
    with log.open("wb") as output, log.open("rb") as reader:
        try:
            proc = subprocess.Popen(cmd, cwd=folder, stdout=output, stderr=subprocess.STDOUT,
                                    stdin=subprocess.DEVNULL, start_new_session=os.name != "nt")
        except FileNotFoundError as exc:
            raise Problem(f"{cmd[0]} is not installed") from exc
        try:
            pending = b""
            while True:
                code = proc.poll()
                check_cancelled(code)
                *lines, pending = (pending + reader.read()).split(b"\n")
                if code is not None:
                    lines.append(pending)
                for line in lines:
                    meter.feed(line.decode("utf-8", "replace").strip())
                meter.check_files(partial_dir, existing)
                now = time.monotonic()
                if limit and meter.size > limit:
                    raise Problem("Fallback exceeded the download size limit.")
                if code is not None:
                    if code:
                        raise Problem("yt-dlp failed: " + (" | ".join(meter.errors) or f"exit {code}"))
                    return
                if now - meter.changed >= IDLE_SECONDS:
                    raise Problem(f"No download progress for {IDLE_SECONDS}s")
                if progress:
                    progress(*meter.status(label, now))
                time.sleep(0.4)
        finally:
            _stop(proc)
