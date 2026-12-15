"""Offline tests using synthetic formats, media fragments and logins."""

import io
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import Mock, patch

from yt_dlp import YoutubeDL
from yt_dlp.cookies import YoutubeDLCookieJar

from scripts.sc import browsers, cli, discover, media, settings, transfer
from scripts.sc.common import Problem


URL = "https://youtu.be/example"
VIDEO = dict(width=1920, height=1080, duration=120, has_audio=False)
COOKIES = ("# Netscape HTTP Cookie File\n"
           "#HttpOnly_.youtube.com\tTRUE\t/\tTRUE\t0\tSESSION\tdemo\n"
           ".other.test\tTRUE\t/\tTRUE\t0\tOTHER\tunrelated\n")


class DownloadTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.dest = self.root / "slice.mp4"

    def test_real_format_selector_order_and_exclusions(self):
        with YoutubeDL({"quiet": True}) as ydl:
            def select(choices, portrait=False, ceiling=None):
                formats = [dict(format_id=str(h), width=3840, height=h, vcodec="vp9",
                                acodec="none", protocol="https") for h in choices]
                if portrait:
                    for f in formats:
                        f["width"], f["height"] = f["height"], f["width"]
                fmt = media._formats("bv*", media._qualities(ceiling))
                selected = ydl._select_formats(formats, ydl.build_format_selector(fmt))
                return [int(f["format_id"]) for f in selected]

            for portrait in (False, True):
                self.assertEqual(select([720, 900, 1080, 1440, 2160], portrait), [1080])
                self.assertEqual(select([720, 900, 1440, 2160], portrait), [720])
                self.assertEqual(select([480, 900, 1440, 2160], portrait), [])
                self.assertEqual(select([720, 1080, 2160], portrait, 720), [720])

    def test_legacy_ceiling_cannot_select_4k(self):
        with patch.object(settings, "DATA", self.root):
            for value, expected in [("null", 1080), ("2160", 1080), ("900", 720)]:
                (self.root / "settings.json").write_text('{"video_height": ' + value + '}')
                self.assertEqual(settings.load()["video_height"], expected)
            with self.assertRaises(Problem):
                settings.load({"download_mode": "invalid"})
        opts = cli.parser().parse_args(["clip", URL, "--download-mode", "full"])
        self.assertEqual(opts.download_mode, "full")

    def test_growing_download_can_pass_both_old_deadlines(self):
        now = 0
        def tick(_delay):
            nonlocal now
            now += 30
            (self.root / "source.mp4.part").write_bytes(b"x" * now)

        process = Mock()
        process.poll.side_effect = lambda: 0 if now >= 600 else None
        with patch.object(transfer.subprocess, "Popen", return_value=process), \
                patch.object(transfer.time, "sleep", side_effect=tick), \
                patch.object(transfer.time, "monotonic", side_effect=lambda: now):
            transfer.download(["yt-dlp"], self.root, "Video", None)
        self.assertEqual(now, 600)

    def test_interrupted_full_video_resumes_then_serves_every_clip(self):
        def fetch(cmd, folder, *args, **kwargs):
            self.assertIn("--continue", cmd)
            self.assertIn("%(format_id)s", cmd[cmd.index("-o") + 1])
            self.assertNotIn("--download-sections", cmd)
            saved = kwargs["partial_dir"]
            self.assertIn(f"temp:{saved.resolve()}", cmd)
            saved.mkdir(exist_ok=True)
            part = saved / "source.137.mp4.part"
            if not part.exists():
                part.write_bytes(b"first")
                (folder / "transfer.log").write_text("sensitive")
                raise KeyboardInterrupt
            self.assertEqual(part.read_bytes(), b"first")
            part.rename(folder / "source.137.mp4")

        def get(plan, start):
            return media.video_slice(URL, [], start, start + 20, self.dest, plan=plan,
                                     cached_audio=True, resolution=1080)

        with patch.object(transfer, "download", side_effect=fetch) as download, \
                patch.object(media, "probe", return_value=VIDEO):
            with self.assertRaises(KeyboardInterrupt):
                get(media.DownloadPlan("full", total=120), 0)
            self.assertEqual(len(list(self.root.rglob("*.part"))), 1)
            self.assertFalse(list(self.root.rglob("*.log")))
            plan = media.DownloadPlan(total=120)
            source, full = get(plan, 0)
            self.assertTrue(full)
            self.assertEqual(get(plan, 45), (source, True))
            self.assertEqual(download.call_count, 2)
            self.assertEqual(list(self.root.iterdir()), [source])

    def test_audio_retry_continues_partial(self):
        def fetch(cmd, folder, *args, **kwargs):
            self.assertIn("--continue", cmd)
            saved = kwargs["partial_dir"]
            saved.mkdir(exist_ok=True)
            part = saved / "source.251.webm.part"
            if not part.exists():
                part.write_bytes(b"first")
                raise Problem("connection lost")
            part.rename(folder / "source.251.webm")

        with patch.object(transfer, "download", side_effect=fetch) as download:
            path = media.audio(URL, [], self.root)
        self.assertEqual(download.call_count, 2)
        self.assertEqual(path.name, "audio.webm")
        self.assertEqual(list(self.root.iterdir()), [path])

    def test_auto_uses_full_once_or_sections_for_sparse_clips(self):
        self.assertTrue(media.DownloadPlan(video_bytes=20_000_000).prefer_full(self.dest))
        self.assertTrue(media.DownloadPlan(video_bytes=400_000_000, coverage=.5).prefer_full(self.dest))
        self.assertFalse(media.DownloadPlan(video_bytes=400_000_000, coverage=.1).prefer_full(self.dest))
        self.assertFalse(media.DownloadPlan(video_bytes=4_000_000_000, coverage=.9).prefer_full(self.dest))
        for mode, expected in (("auto", 1), ("sections", 0)):
            plan = media.DownloadPlan(mode, total=120)
            with patch.object(transfer, "download", side_effect=Problem("stalled")) as fetch:
                for start in (0, 45):
                    with self.assertRaises(Problem):
                        media.video_slice(URL, [], start, start + 20, self.dest, plan=plan,
                                          resolution=1080)
                full = [call for call in fetch.call_args_list if "--download-sections" not in call.args[0]]
                self.assertEqual(len(full), expected)

    def test_full_download_must_cover_the_recording(self):
        def fetch(cmd, folder, *args, **kwargs):
            (folder / "source.137.mp4").write_bytes(b"short")
        with patch.object(transfer, "download", side_effect=fetch), \
                patch.object(media, "probe", return_value=VIDEO):
            with self.assertRaisesRegex(Problem, "incomplete"):
                media.video_slice(URL, [], 0, 30, self.dest, resolution=1080, cached_audio=True,
                                  plan=media.DownloadPlan("full", total=3600))
        self.assertFalse(list(self.root.iterdir()))

    def test_changed_formats_recheck_before_switching_to_720(self):
        def fetch(cmd, folder, *args, **kwargs):
            fmt = cmd[cmd.index("-f") + 1]
            if "[height=1080]" in fmt:
                raise Problem("Requested format is not available")
            self.assertIn("[height=720]", fmt)
            (folder / "source.mp4").write_bytes(b"available")

        plan = media.DownloadPlan("sections", total=120)
        with patch.object(media, "metadata", return_value={"video_sizes": [(1280, 720)]}) as check, \
                patch.object(transfer, "download", side_effect=fetch), \
                patch.object(media, "probe", return_value=dict(VIDEO, width=1280, height=720)):
            for start in (0, 45):
                path, full = media.video_slice(URL, [], start, start+20, self.root / f"{start}.mp4",
                                               plan=plan, resolution=1080, cached_audio=True)
                self.assertFalse(full)
                self.assertTrue(path.exists())
            check.assert_called_once()
        self.assertTrue(plan.fallback_720)

    def test_stall_does_not_downgrade(self):
        with patch.object(media, "metadata") as check, \
                patch.object(transfer, "download", side_effect=Problem("No download progress")) as fetch:
            with self.assertRaisesRegex(Problem, "No download progress"):
                media.video_slice(URL, [], 0, 20, self.dest, resolution=1080, cached_audio=True)
            check.assert_not_called()
            for call in fetch.call_args_list:
                self.assertNotIn("[height=720]", str(call))

    def test_cookie_file_is_isolated_filtered_and_cleaned_on_interrupt(self):
        source = self.root / "my cookies.txt"
        source.write_text(COOKIES, encoding="utf-8")
        parser = cli.parser()
        opts = parser.parse_args(["clip", URL, "--cookies-file", str(source)])
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            parser.parse_args(["clip", URL, "--cookies", "firefox", "--cookies-file", str(source)])
        with self.assertRaises(KeyboardInterrupt):
            with browsers.job_login(opts.cookies, youtube=True) as temp:
                self.assertNotEqual(source, temp)
                self.assertEqual(media.ytdlp_args(URL, temp)[-2:], ["--cookies", str(temp)])
                self.assertIn("SESSION", temp.read_text())
                self.assertNotIn("OTHER", temp.read_text())
                temp.write_text("rewritten by downloader")
                raise KeyboardInterrupt
        self.assertFalse(temp.parent.exists())
        self.assertEqual(source.read_text(), COOKIES)

    def test_browser_is_read_once_only_when_explicitly_requested(self):
        jar = YoutubeDLCookieJar()
        jar.load(io.StringIO(COOKIES))
        with patch("yt_dlp.cookies.extract_cookies_from_browser", return_value=jar) as read:
            with browsers.job_login(None, youtube=True) as login:
                self.assertIsNone(login)
                self.assertIn("--ignore-config", media.ytdlp_args(URL, login))
            read.assert_not_called()
            with browsers.job_login("firefox", youtube=True) as temp:
                self.assertIn("SESSION", temp.read_text())
                self.assertNotIn("OTHER", temp.read_text())
                self.assertNotIn("--cookies-from-browser", media.ytdlp_args(URL, temp))
            read.assert_called_once_with("firefox", None)
            self.assertFalse(temp.exists())

    def test_bad_cookie_file_is_never_printed(self):
        path = self.root / "cookies.txt"
        path.write_text("# Netscape HTTP Cookie File\ninvalid-secret")
        with self.assertRaises(browsers.LoginError) as error:
            with browsers.job_login(path, youtube=True):
                self.fail("invalid file accepted")
        self.assertNotIn("invalid-secret", str(error.exception))

    def test_guest_success_skips_even_a_missing_profile_or_cookie_file(self):
        for option, value in [("--cookies", "chrome:Profile 2"),
                              ("--cookies-file", str(self.root / "absent.txt"))]:
            with patch.object(browsers, "detected") as detected, patch.object(
                    browsers, "job_login") as login:
                opts = cli.parser().parse_args(["clip", URL, option, value])
                with media.download_session(URL, opts.cookies) as fetch:
                    for _ in range(3):
                        args = fetch(lambda url, args: args)
                        self.assertNotIn("--cookies", args)
                        self.assertNotIn("--cookies-from-browser", args)
                detected.assert_not_called()
                login.assert_not_called()

    def test_block_during_video_retries_only_that_download(self):
        calls = []
        def download(cmd, folder, *args, **kwargs):
            calls.append(cmd)
            self.assertNotIn("--download-sections", cmd)
            if "--cookies" not in cmd:
                raise Problem("HTTP Error 403: Forbidden")
            (folder / "source.137.mp4").write_bytes(b"video")

        with patch.object(transfer, "download", side_effect=download), \
                patch.object(browsers, "_youtube_login") as read, \
                patch.object(media, "probe", return_value=VIDEO), \
                media.download_session(URL, "firefox") as fetch:
            preflight = Mock(return_value={})
            fetch(preflight)
            read.assert_not_called()
            plan = media.DownloadPlan(total=120, video_bytes=1024)
            path, full = fetch(media.video_slice, 5, 35, self.dest, plan=plan,
                               resolution=1080, cached_audio=True)
            self.assertTrue(full)
            self.assertTrue(path.is_file())
            preflight.assert_called_once()
            self.assertEqual(len(calls), 2)
            self.assertNotIn("--cookies", calls[0])
            current = fetch(lambda url, args: args)
            cookie_path = Path(current[current.index("--cookies") + 1])
            self.assertIn(str(cookie_path), calls[1])
            read.assert_called_once_with("firefox", cookie_path)
        self.assertFalse(cookie_path.exists())

    def test_guest_search_uses_supplied_file_only_after_sign_in_request(self):
        source = self.root / "login.txt"
        source.write_text(COOKIES, encoding="utf-8")
        denied = Problem("Sign in to confirm you're not a bot")
        with patch.object(discover, "run", side_effect=[denied, '{"entries":[{"id":"example"}]}']) as run:
            found = discover.youtube("gaming", "week", cookies=source)
        self.assertEqual(len(found), 1)
        first, retry = [call.args[0] for call in run.call_args_list]
        self.assertNotIn("--cookies", first)
        copy = Path(retry[retry.index("--cookies") + 1])
        self.assertNotEqual(copy, source)
        self.assertFalse(copy.exists())
        self.assertEqual(source.read_text(), COOKIES)

    def test_no_login_for_stalls_missing_formats_or_rate_limits(self):
        with patch.object(browsers, "job_login") as login:
            for reason in ("No download progress", "Requested format is not available", "HTTP Error 429"):
                with media.download_session(URL, "chrome") as fetch, patch.object(
                        media, "run", side_effect=Problem(reason)) as run:
                    with self.assertRaises(Problem):
                        fetch(media.metadata, self.root)
                    run.assert_called_once()
            login.assert_not_called()

    def test_rejected_login_does_not_loop_and_menu_retry_skips_guest(self):
        for retry, calls in [(False, 2), (True, 1)]:
            with patch.object(browsers, "_youtube_login") as read, \
                    media.download_session(URL, "firefox", login_retry=retry) as fetch, \
                    patch.object(media, "run", side_effect=Problem("Login required")) as run:
                with self.assertRaises(media.LoginRequired):
                    fetch(media.metadata, self.root)
                self.assertEqual(run.call_count, calls)
                self.assertIn("--cookies", run.call_args.args[0])
                read.assert_called_once()
