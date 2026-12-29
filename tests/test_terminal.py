"""Offline CLI checks. Run with Kinetiq's private Python via unittest discover -s tests."""

import io
import json
import os
import signal
import sys
import tempfile
import time
import unittest
from contextlib import ExitStack
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import patch

import readchar
from rich.console import Console

from scripts import kinetiq, sc
from scripts.sc import browsers, listen, subs
from scripts.sc import brains, cli, highlights, installation, media, pipeline, produce, providers, settings, transfer, updater, terminal as ui
from scripts.sc.common import Problem, cancelled


class CaptionTests(unittest.TestCase):
    def test_hinglish_keeps_spoken_words_and_latin_names(self):
        self.assertEqual(subs.roman_hindi("अरे भाई! क्या हो रहा है? Hello, Lucia!"),
                         "arre bhai! kya ho raha hai? Hello, Lucia!")
        self.assertEqual(subs.roman_hindi("मुझे नहीं पता।"), "mujhe nahi pata.")

    def test_intervals_do_not_overlap_or_freeze(self):
        words = [dict(s=0, e=7, w="Hello"), dict(s=7, e=7, w="bad"),
                 dict(s=7, e=7.5, w="one"), dict(s=7.25, e=7.8, w="two"),
                 dict(s=7.25, e=7.8, w="two"), dict(s=7.9, e=9, w="end")]
        with tempfile.TemporaryDirectory() as tmp:
            path = subs.write(words, 8, Path(tmp) / "test.ass", settings.DEFAULTS)
            events = [line.split(",")[1:3] for line in path.read_text("utf8").splitlines()
                      if line.startswith("Dialogue:")]
        self.assertEqual(len(events), 4)
        self.assertLess(events[0][1], "0:00:01.50")
        self.assertEqual(events[-1][1], "0:00:08.00")
        self.assertTrue(all(a < b for a, b in events))
        self.assertTrue(all(a[1] <= b[0] for a, b in zip(events, events[1:])))

    def test_short_windows_preserve_clip_relative_time(self):
        import numpy as np
        samples = np.zeros(14 * listen.RATE, dtype=np.float32)
        def fake(model, samples, language, offset, **kwargs):
            self.assertTrue(kwargs["hinglish"])
            return [dict(s=offset, e=offset + .5, w="भाई")], "hi"
        with patch.object(listen, "transcribe", side_effect=fake), patch.object(
                installation, "model_ready", return_value=True):
            words = listen.caption_words(samples, "hi", settings.DEFAULTS, lambda _: None)
        self.assertEqual([w["w"] for w in words], ["bhai", "bhai"])
        self.assertGreaterEqual(words[1]["s"], 6)

    def test_non_hindi_and_native_script_opt_out(self):
        for lang, text, enabled in [("es", "Hola", True), ("hi", "भाई", False)]:
            original = [dict(s=0, e=.5, w=text)]
            cfg = dict(settings.DEFAULTS, hinglish=enabled)
            with patch.object(listen, "transcribe", return_value=(original, lang)):
                self.assertEqual(listen.caption_words([], lang, cfg, lambda _: None), original)


class TerminalTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.output = io.StringIO()
        self.stack.enter_context(patch.dict(os.environ, {"TERM": "xterm-256color"}))
        self.console = Console(file=self.output, width=88, force_terminal=True, color_system=None,
                               highlight=False, markup=False, legacy_windows=False, force_interactive=True)
        self.stack.enter_context(patch.object(ui, "console", self.console))
        home = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.stack.enter_context(patch.object(providers, "PREFERENCE", home / "provider.txt"))

    def test_arrows_and_branding(self):
        self.stack.enter_context(patch.object(providers, "installed", return_value=["agy", "claude", "codex"]))
        ui.banner()
        with patch.object(sys.stdin, "isatty", return_value=True), patch.object(
            readchar, "readkey", side_effect=[readchar.key.UP, "\r", readchar.key.DOWN,
                                             readchar.key.DOWN, "\r", "5"]
        ):
            self.assertEqual(ui.choose("Main menu", ui.ACTIONS), "q")
            self.assertEqual(ui.provider(), "codex")
            self.assertEqual(ui.choose("Main menu", ui.ACTIONS), "5")
        self.assertIn("Turn hours into highlights.", self.output.getvalue())
        self.assertIn("Local-first · Open-source · CLI-native", self.output.getvalue())
        logo_width = max(map(len, ui.LOGO.splitlines()))
        self.assertIn("~Made by Asmit !!".rjust(logo_width), self.output.getvalue().splitlines())

    def test_kinetiq_brand_and_legacy_install(self):
        from scripts.sc.paths import preferred_directory
        root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.assertEqual(cli.parser().prog, "kinetiq")
        def selected():
            return preferred_directory(root, "Kinetiq", "FrameNexus", "ClipKit")

        self.assertEqual(selected(), root / "Kinetiq")
        (root / "ClipKit").mkdir()
        self.assertEqual(selected(), root / "ClipKit")
        (root / "FrameNexus").mkdir()
        self.assertEqual(selected(), root / "FrameNexus")
        (root / "Kinetiq").mkdir()
        self.assertEqual(selected(), root / "Kinetiq")

    def test_kinetiq_banner_widths(self):
        for width, expected in [(80, "██╗  ██╗██╗███╗"), (42, "█   █ ███ █   █"), (29, "Kinetiq")]:
            output = io.StringIO()
            with patch.object(ui, "console", Console(file=output, width=width, color_system=None)):
                ui.banner()
            self.assertIn(expected, output.getvalue())

    def test_provider_persists_and_can_be_overridden(self):
        with patch.object(providers.shutil, "which", side_effect=lambda name: name in ("codex", "opencode")):
            self.assertEqual(providers.installed(), ["codex", "opencode"])
            with patch.object(ui, "choose", side_effect=["1", "2", "q"]) as menu:
                self.assertEqual(ui.provider(startup=True), "codex")
                self.assertEqual(ui.provider(providers.saved(), startup=True), "codex")
                self.assertEqual(menu.call_count, 1)
                self.assertEqual(ui.provider("codex"), "opencode")
                self.assertEqual(ui.provider("opencode"), "opencode")
        self.assertEqual(cli.parser().parse_args(["clip"]).brain, "opencode")
        self.assertEqual(cli.parser().parse_args(["clip", "--brain", "codex"]).brain, "codex")
        self.assertEqual(providers.saved(), "opencode")

    def test_provider_removed_or_none_installed(self):
        providers.save("codex")
        with patch.object(providers, "installed", return_value=[]), patch.object(ui, "choose") as menu:
            self.assertIsNone(ui.provider(providers.saved(), startup=True))
            menu.assert_not_called()
        with patch.object(providers, "installed", return_value=["agy"]), patch.object(
                ui, "choose", return_value="1"):
            self.assertEqual(ui.provider(providers.saved(), startup=True), "agy")
        self.assertEqual(providers.saved(), "agy")

    def test_ready_needs_no_confirmation(self):
        with patch.object(installation, "inspect_install", return_value={}), patch.object(
                ui, "choose") as choose, patch.object(installation, "repair") as repair:
            self.assertTrue(installation.ensure(startup=True))
            choose.assert_not_called()
            repair.assert_not_called()

    def test_repair_then_recheck(self):
        issue = {"models": "Whisper base"}
        with patch.object(installation, "inspect_install", side_effect=[issue, {}]) as check, patch.object(
                ui, "choose", return_value="1"), patch.object(installation, "repair") as repair:
            self.assertTrue(installation.ensure(startup=True))
            repair.assert_called_once_with(issue)
            self.assertEqual(check.call_count, 2)

    def test_failed_repair_stays_in_check(self):
        with patch.object(installation, "inspect_install", return_value={"node": "Node.js"}), patch.object(
                ui, "choose", side_effect=["1", "q"]), patch.object(
                installation, "repair", side_effect=OSError("cannot install")):
            self.assertFalse(installation.ensure(startup=False))
            self.assertIn("cannot install", self.output.getvalue())

    def test_only_missing_video_components_trigger_setup(self):
        with patch.object(installation, "install_system") as system, patch.object(
                installation.subprocess, "run") as run:
            installation.repair({"ffmpeg": "ffprobe"})
            system.assert_called_once_with("ffmpeg")
            run.assert_not_called()
            installation.repair({"packages": "OpenCV"})
            self.assertEqual(run.call_args.args[0][-1], "--repair")
            system.assert_called_once_with("ffmpeg")

    def test_no_provider_search_only(self):
        with patch.object(installation, "inspect_install", return_value={"ai": "AI CLI"}), patch.object(
                ui, "choose", return_value="3"), patch.object(installation, "repair") as repair:
            self.assertTrue(installation.ensure(startup=True))
            repair.assert_not_called()

    def test_live_counts(self):
        with ui.progress() as display:
            job = ui.StreamProgress(display, 1)
            job.begin("3/5  Transcribe")
            job.update(1, 2)
            display.refresh()
            self.assertEqual(display.tasks[0].percentage, 50)
            job.transfer("Fetch video 1/2", None)
            self.assertFalse(display.tasks[0].visible)
            self.assertIsNone(display.tasks[1].total)
            job.transfer("Fetch video 1/2", 0.23)
            self.assertEqual(display.tasks[1].percentage, 23)
            job.detail("Captions")
            self.assertEqual(len(display.tasks), 1)
            self.assertTrue(display.tasks[0].visible)
            self.assertEqual(display.tasks[0].percentage, 50)
            job.begin("4/5  Rank")
            self.assertIsNone(display.tasks[0].total)
            job.close()
            self.assertFalse(display.tasks)
        self.assertIn("1/2", self.output.getvalue())

    def test_transfer_progress_uses_bytes_and_media_time(self):
        meter = transfer.Meter(duration=20)
        meter.feed("out_time_us=5000000")
        meter.feed("total_size=1500000")
        text, fraction = meter.status("Fetch", meter.started + 2)
        self.assertEqual(fraction, 0.25)
        self.assertIn("1.5 MB", text)
        before = meter.changed
        meter.feed("out_time_us=5000000")
        meter.feed("ERROR: retrying https://example.com/signed-private-link")
        self.assertEqual(meter.changed, before)
        self.assertNotIn("signed-private-link", str(meter.errors))
        native = transfer.Meter()
        native.feed("FN 3000 NA 5000")
        self.assertEqual(native.status("Audio", native.started + 1)[1], 0.6)

    def test_stalled_attempt_stops_its_process(self):
        root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        with patch.object(transfer.subprocess, "Popen") as popen, patch.object(
                transfer, "IDLE_SECONDS", 0), patch.object(transfer, "_stop") as stop:
            popen.return_value.poll.return_value = None
            with self.assertRaisesRegex(Problem, "No download progress"):
                transfer.download(["yt-dlp"], root, "Fetch video", None)
            stop.assert_called_once_with(popen.return_value)

    def test_interrupt_does_not_retry_or_start_clip_two(self):
        root = self.fixture()
        answer = json.dumps([dict(start=4, end=26, score=75), dict(start=54, end=76, score=95)])
        def interrupted(*args, **kwargs):
            transfer.Meter().feed("ERROR: Interrupted by user")
        with patch.object(brains, "ask", return_value=answer), patch.object(
                transfer, "download", side_effect=interrupted) as download, patch.object(
                sys, "stderr", new_callable=io.StringIO) as err:
            self.assertEqual(cli.main(["clip", "demo", "--clips", "2"]), 130)
        download.assert_called_once()
        self.assertIn("Stopped", err.getvalue())
        self.assertNotIn("Traceback", err.getvalue())
        self.assertNotIn("clip 2:", self.output.getvalue())
        self.assertNotIn("All renders failed", self.output.getvalue())
        self.assertFalse(cancelled.is_set())
        self.assertTrue(list((root / "cache").rglob("audio.webm")))
        self.assertTrue(list((root / "cache").rglob("*.answer.json")))

    def test_child_interrupt_restores_console_handler(self):
        before = signal.getsignal(signal.SIGINT)
        with patch.object(kinetiq.subprocess, "call", side_effect=KeyboardInterrupt):
            self.assertEqual(kinetiq.run_child(["test"]), 130)
        self.assertIs(signal.getsignal(signal.SIGINT), before)

    def test_cached_youtube_audio_skips_second_remote_audio(self):
        root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        def fetch(cmd, folder, *args, **kwargs):
            self.assertNotIn("+ba", cmd[cmd.index("-f") + 1])
            (folder / "source.mp4").write_bytes(b"video only")
        info = dict(width=1920, height=1080, has_audio=False, duration=30)
        with patch.object(transfer, "download", side_effect=fetch) as download, patch.object(
                media, "probe", return_value=info):
            args = ("https://youtu.be/test", [], 15, 45, root / "slice.mp4", 1080)
            for _ in range(2):
                path, full = media.video_slice(*args, cached_audio=True)
                self.assertFalse(full)
                self.assertEqual(path.read_bytes(), b"video only")
            download.assert_called_once()

    def test_retry_preserves_hd_then_size_limited_direct(self):
        root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        attempts = []
        def fetch(cmd, folder, label, progress, **kwargs):
            attempts.append(cmd)
            if len(attempts) < 3:
                (folder / "source.mp4.part").write_bytes(b"partial")
                raise Problem("No download progress")
            (folder / "source.mp4").write_bytes(b"whole")

        info = dict(width=1920, height=1080, has_audio=True, duration=80)
        with patch.object(transfer, "download", side_effect=fetch), patch.object(
                media, "probe", return_value=info):
            path, full = media.video_slice("https://youtu.be/test", [], 20, 50,
                                           root / "slice.mp4", resolution=1080)
        self.assertTrue(full)
        self.assertEqual(list(root.iterdir()), [path])
        self.assertIn("--download-sections", attempts[0])
        for cmd in attempts:
            fmt = cmd[cmd.index("-f") + 1]
            self.assertTrue(all("[height=1080]" in part or "[width=1080]" in part for part in fmt.split("/")))
            self.assertIn("res,fps,br", cmd)
        self.assertNotIn("--download-sections", attempts[2])
        self.assertIn("--max-filesize", attempts[2])
        self.assertTrue(all("--cookies-from-browser" not in cmd for cmd in attempts))

    def test_selects_only_1080_then_720_and_rejects_sd(self):
        meta = {"video_sizes": [[640, 360], [1280, 720], [1920, 1080], [3840, 2160]]}
        self.assertEqual(media.hd_target(meta, settings.DEFAULTS["video_height"]), 1080)
        self.assertEqual(media.hd_target(meta, 1080), 1080)
        self.assertEqual(media.hd_target(meta, 2160), 1080)
        self.assertEqual(media.hd_target(meta, 720), 720)
        self.assertEqual(media.hd_target({"video_sizes": [[1600, 900], [1280, 720]]}, None), 720)
        self.assertEqual(media.hd_target({"video_sizes": [[1080, 1920]]}, None), 1080)
        self.assertIsNone(media.hd_target({}, None))
        with self.assertRaisesRegex(Problem, "1080p or 720p"):
            media.hd_target({"video_sizes": [[3840, 2160], [1600, 900]]}, None)
        with self.assertRaisesRegex(Problem, "Only 360p"):
            media.hd_target({"video_sizes": [[640, 360]]}, None)

    def test_low_resolution_cache_and_downloads_are_refused(self):
        root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        dest = root / "slice.mp4"
        dest.write_bytes(b"old")
        def fetch(cmd, folder, *args, **kwargs):
            (folder / "source.mp4").write_bytes(b"low")
        for height, target in [(360, 720), (720, 1080), (2160, 1080), (900, 720)]:
            info = dict(width=3840, height=height, has_audio=True, duration=90)
            with patch.object(media, "probe", return_value=info), patch.object(
                    transfer, "download", side_effect=fetch) as download:
                with self.assertRaisesRegex(Problem, "Expected"):
                    media.video_slice("https://example.org/test", [], 10, 30, dest, resolution=target)
                self.assertEqual(download.call_count, 3)
            self.assertEqual(dest.read_bytes(), b"old")
            self.assertFalse(list(root.glob("direct*.mp4")))

    def test_access_errors_and_live_sources_skip_direct(self):
        root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        for reason, live, count in [("HTTP 429", False, 1), ("stalled", True, 2)]:
            with patch.object(transfer, "download", side_effect=Problem(reason)) as fetch:
                with self.assertRaises(media.YouTubeAccess if not live else Problem):
                    media.video_slice("https://youtu.be/test", [], 10, 40,
                                      root / "slice.mp4", 1080, live=live)
                self.assertEqual(fetch.call_count, count)

    def test_auto_encoder_and_cpu_override(self):
        self.assertTrue(cli.parser().parse_args(["clip", "demo"]).fast)
        self.assertTrue(cli.parser().parse_args(["clip", "demo", "--fast"]).fast)
        self.assertFalse(cli.parser().parse_args(["clip", "demo", "--cpu"]).fast)
        self.assertEqual(produce.video_encoder(False), "libx264")

    def fixture(self):
        root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        block = {"length": 120, "words": [{"s": i, "e": i + 0.8, "w": "hello"}
                                          for i in range(120)], "volume": [-21] * 120}
        self.stack.enter_context(patch.object(pipeline, "CACHE", root / "cache"))
        self.stack.enter_context(patch.object(pipeline, "OUTPUT", root / "out"))
        for name in ("demo", "second"):
            work = pipeline.work_dir(name)
            (work / "blocks").mkdir()
            (work / "blocks" / "0000.json").write_text(json.dumps(block))
            (work / "audio.webm").touch()
        def check_video(cmd, **kwargs):
            self.assertIn("--check-formats", cmd)
            self.assertIn("--simulate", cmd)
            self.assertIn(cmd[-1], ("demo", "second"))
            return json.dumps(dict(channel=cmd[-1], title="Demo [red]", width=1920, height=1080))
        self.stack.enter_context(patch.object(pipeline, "probe", return_value={"duration": 120}))
        self.stack.enter_context(patch.object(pipeline.listen, "chat_speed", return_value=[]))
        self.stack.enter_context(patch.object(ui, "gpu", return_value="Test adapter"))
        self.stack.enter_context(patch.object(produce, "video_encoder", return_value="libx264"))
        self.stack.enter_context(patch.object(brains, "choose", return_value="claude"))
        self.stack.enter_context(patch.object(settings, "load", return_value=settings.DEFAULTS))
        self.stack.enter_context(patch("scripts.sc.common.need"))
        self.stack.enter_context(patch.object(cli.ffmpeg_tools, "check", return_value=None))
        self.stack.enter_context(patch.object(media, "run", side_effect=check_video))
        return root

    def test_flat_output_folders(self):
        root = Path(self.stack.enter_context(tempfile.TemporaryDirectory())) / "Kinetiq Outputs"
        self.assertEqual(pipeline.video_folder(root, "GTA 😈 | VI"), root / "GTA 😈 _ VI")
        self.assertEqual(pipeline.video_folder(root, "GTA 😈 | VI"), root / "GTA 😈 _ VI (2)")
        self.assertEqual(pipeline.video_folder(root, ".."), root / "Video")
        self.assertEqual(pipeline.video_folder(root, "CON"), root / "_CON")

    def test_cutoff_is_per_video_and_best_always_survives(self):
        def scores(values, threshold=settings.DEFAULTS["min_score"]):
            picks = [dict(start=i * 30, end=i * 30 + 20, score=s) for i, s in enumerate(values)]
            return [p["score"] for p in highlights.best(picks, 3, threshold)]

        self.assertEqual(scores([60, 80, 59]), [60, 80])
        self.assertEqual(scores([24, 32, 23]), [24, 32])
        self.assertEqual(scores([10, 9]), [10])
        self.assertEqual(scores([5, 7, 6]), [7])
        self.assertEqual(scores([9, 10], 40), [10])

    def test_reselect_cached_answers_without_calling_provider(self):
        work = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        heard = {"words": [dict(s=i, e=i + 0.8, w="hello") for i in range(120)]}
        video = dict(title="Demo", name="Creator", topic="test")
        answer = json.dumps([dict(start=4, end=26, score=10), dict(start=54, end=76, score=12)])
        with patch.object(brains, "ask", return_value=answer) as ask:
            cfg = dict(settings.DEFAULTS, clips=1)
            first = highlights.pick(heard, [], [], 0, 120, work, cfg, video, "codex")
            self.assertEqual([c["score"] for c in first], [12])
            cfg["clips"] = 2
            second = highlights.pick(heard, [], [], 0, 120, work, cfg, video, "codex")
            self.assertEqual([c["score"] for c in second], [10, 12])
            ask.assert_called_once()

    def test_empty_ranking_renders_one_unranked_clip(self):
        root = self.fixture()
        def render(i, pick, ctx, cfg, memory):
            ctx["outdir"].mkdir(parents=True, exist_ok=True)
            return dict(pick, file=f"{i}.mp4", look="crop", seconds=pick["end"] - pick["start"])

        with patch.object(brains, "ask", return_value="[]"), patch.object(
            produce, "make", side_effect=render
        ) as make:
            self.assertEqual(cli.main(["clip", "demo"]), 0, self.output.getvalue())
        make.assert_called_once()
        self.assertIn("Unranked", self.output.getvalue())
        sheet = next((root / "out").rglob("POSTING.md")).read_text(encoding="utf-8")
        self.assertIn("Unranked", sheet)
        self.assertIn("No highlights were ranked", sheet)
        self.assertNotIn("qualified as a highlight", sheet)

    def test_fewer_highlights_explained_in_summary_and_posting_sheet(self):
        root = self.fixture()
        answer = json.dumps([dict(start=i * 30, end=i * 30 + 20, score=score)
                             for i, score in enumerate([92, 81, 40, 12])])

        def render(i, pick, ctx, cfg, memory):
            return dict(pick, file=f"{i}.mp4", look="crop", seconds=20)

        with patch.object(settings, "load", side_effect=lambda opts: dict(settings.DEFAULTS, clips=opts["clips"])), \
                patch.object(brains, "ask", return_value=answer), patch.object(produce, "make", side_effect=render):
            self.assertEqual(cli.main(["clip", "demo", "--clips", "4"]), 0, self.output.getvalue())
        note = "Saved 2 of 4 requested clips. Only 2 moments qualified as highlights."
        self.assertIn(note, self.output.getvalue())
        sheet = next((root / "out").rglob("POSTING.md")).read_text(encoding="utf-8")
        self.assertIn(note, sheet)
        self.assertNotIn("renders failed", self.output.getvalue())

    def test_clip_count_note_distinguishes_selection_and_render_failures(self):
        picks = [{"score": 90}, {"score": 85}]
        self.assertEqual(pipeline.clip_count_note(2, picks, 2), "")
        self.assertIn("Only 1 moment qualified as a highlight.", pipeline.clip_count_note(4, picks[:1], 1))
        self.assertEqual(pipeline.clip_count_note(2, picks, 1),
                         "Saved 1 of 2 requested clips. 1 selected clip could not be rendered.")
        mixed = pipeline.clip_count_note(4, picks, 1)
        self.assertIn("Only 2 moments qualified as highlights.", mixed)
        self.assertIn("1 selected clip could not be rendered.", mixed)

    def test_sparse_speech_fallback_respects_section(self):
        words = [dict(s=i, e=i + 0.5, w="hello") for i in [61, 112, 114, 118]]
        pick = highlights.speech_fallback(words, 60, 120, settings.DEFAULTS)
        self.assertEqual((pick["start"], pick["end"]), (90, 120))
        self.assertIsNone(pick["score"])
        with self.assertRaises(Problem):
            highlights.speech_fallback([], 60, 120, settings.DEFAULTS)

    def test_parallel_results_rank_by_score(self):
        root = self.fixture()
        def render(i, pick, ctx, cfg, memory):
            ctx["detail"]("Encoding")
            ctx["outdir"].mkdir(parents=True, exist_ok=True)
            return dict(pick, file=f"{i}.mp4", look="crop", seconds=22)

        answer = json.dumps([dict(start=4, end=26, title="Earlier", score=75),
                             dict(start=54, end=76, title="Best", score=98)])
        with patch.object(brains, "ask", return_value=answer), patch.object(
            produce, "make", side_effect=render
        ):
            self.assertEqual(cli.main(["clip", "demo", "second"]), 0)
        text = self.output.getvalue()
        self.assertIn("4 saved", text)
        self.assertLess(text.index("Best"), text.index("Earlier"))
        self.assertEqual(len(list((root / "out").rglob("clips.json"))), 2)
        self.assertEqual({p.name for p in (root / "out").iterdir()}, {"Demo [red]", "Demo [red] (2)"})

    def test_source_paths_and_links(self):
        root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        path = root / "Local video 😈.mp4"
        path.touch()
        for raw in (str(path), f'  "{path}" ', f"'{path}'"):
            self.assertEqual(media.source(raw), path.resolve())
        url = "https://example.com/watch/video.mp4"
        self.assertEqual(media.source(f'"{url}"'), url)
        with self.assertRaisesRegex(Problem, "not found"):
            media.source(str(root / "missing.mp4"))
        with self.assertRaisesRegex(Problem, "folder"):
            media.source(str(root))

    def test_youtube_access_messages(self):
        link = "https://youtu.be/0r7M6YgQNQ4?si=example"
        for reason, expected in [
            ("Sign in to confirm you’re not a bot", "bot check"),
            ("Sign in to confirm your age", "age verification"),
            ("Sign in to confirm your identity", "requires sign-in"),
            ("HTTP Error 429: Too Many Requests", "rate-limiting"),
            ("ERROR: Could not copy Chrome cookie database.", "Fully exit"),
        ]:
            exc = media.friendly(Problem(reason), link)
            self.assertIsInstance(exc, media.YouTubeAccess)
            self.assertIn(expected, str(exc))
        self.assertNotIsInstance(media.friendly(Problem("not a bot"), "https://youtube.com.example.org"),
                                 media.YouTubeAccess)

    def test_youtube_retry_is_opt_in_and_preserves_settings(self):
        args = ["clip", "https://youtu.be/example", "--clips", "2", "--brain", "codex"]
        self.stack.enter_context(patch.dict(sys.modules, {"sc": sc, "sc.cli": cli}))
        detected = self.stack.enter_context(patch.object(browsers, "detected", return_value={
            "chrome": [Path("Chrome/Default")], "helium": [Path("Helium/Default")]}))
        with patch.object(ui, "choose", side_effect=["1", "q"]), patch.object(
                cli, "main", return_value=cli.YOUTUBE_ACCESS_EXIT) as run:
            kinetiq.run_interactive(args)
            self.assertEqual(run.call_count, 2)
            for call in run.call_args_list:
                self.assertEqual(call.args[0], args)
                self.assertFalse(call.kwargs["login_retry"])
        detected.assert_not_called()
        with patch.object(ui, "choose", side_effect=["2", "q"]), patch.object(
                cli, "main", return_value=cli.YOUTUBE_ACCESS_EXIT) as run:
            kinetiq.run_interactive(args)
            self.assertEqual(run.call_count, 1)
        with patch.object(ui, "choose", side_effect=["2", "2", "r", "1"]) as choose, patch.object(
                cli, "main", side_effect=[4, 4, 4, 0]) as run:
            kinetiq.run_interactive(args)
            self.assertEqual([row[1] for row in choose.call_args_list[1].args[1]],
                             ["Chrome", "Helium", "Cancel"])
            for call in run.call_args_list[1:3]:
                self.assertEqual(call.args[0], args + ["--cookies", "helium:Default"])
                self.assertTrue(call.kwargs["login_retry"])
            self.assertEqual(run.call_args_list[3].args[0], args)
            self.assertFalse(run.call_args_list[3].kwargs["login_retry"])
        with patch.object(ui, "choose", return_value="3"), patch.object(
                kinetiq, "prompt", return_value=f'"{Path(__file__).resolve()}"'), patch.object(
                cli, "main", side_effect=[4, 0]) as run:
            kinetiq.run_interactive(args)
            self.assertEqual(run.call_args.args[0], ["clip", str(Path(__file__).resolve()), *args[2:]])
        with patch.object(ui, "choose", side_effect=["4", "r", "1"]), patch.object(
                kinetiq, "prompt", return_value=f'"{Path(__file__).resolve()}"'), patch.object(
                cli, "main", side_effect=[4, 4, 4, 0]) as run:
            kinetiq.run_interactive(args)
            for call in run.call_args_list[1:3]:
                self.assertEqual(call.args[0], args + ["--cookies-file", str(Path(__file__).resolve())])
                self.assertTrue(call.kwargs["login_retry"])
            self.assertEqual(run.call_args.args[0], args)

    def test_youtube_access_exit(self):
        self.fixture()
        with patch.object(media, "metadata", side_effect=media.LoginRequired("bot check")):
            self.assertEqual(cli.main(["clip", "https://youtu.be/example"]), cli.YOUTUBE_ACCESS_EXIT)
        self.assertIn("bot check", self.output.getvalue())

    def test_interactive_no_login_menu_for_rate_limit_or_missing_formats(self):
        self.fixture()
        self.stack.enter_context(patch.dict(sys.modules, {"sc": sc, "sc.cli": cli}))
        for error in ("HTTP Error 429", "Requested format is not available"):
            with patch.object(media, "run", side_effect=Problem(error)), patch.object(ui, "choose") as menu:
                self.assertEqual(kinetiq.run_interactive(["clip", "https://youtu.be/example"]), 1)
                menu.assert_not_called()

    def test_access_denied_before_audio_even_with_cached_work(self):
        root = self.fixture()
        link = "https://youtu.be/example"
        work = pipeline.work_dir(link)
        for cached in (False, True):
            if cached:
                (work / "meta.json").write_text(json.dumps(dict(
                    title="Old result", name="Creator", video_sizes=[[1920, 1080]], _at=time.time())))
                (work / "audio.webm").write_bytes(b"prior audio")
            with patch.object(media, "run", side_effect=Problem("Sign in to confirm your age")) as run, \
                    patch.object(media, "audio") as audio, patch.object(listen, "scan") as scan, \
                    patch.object(highlights, "pick") as rank, patch.object(produce, "make") as render:
                self.assertEqual(cli.main(["clip", link]), cli.YOUTUBE_ACCESS_EXIT)
            run.assert_called_once()
            self.assertIn("--check-formats", run.call_args.args[0])
            self.assertNotIn("--cookies-from-browser", run.call_args.args[0])
            for step in (audio, scan, rank, render):
                step.assert_not_called()
            self.assertFalse((root / "out").exists())
            self.assertFalse(list(work.glob("check-*")))
        self.assertEqual((work / "audio.webm").read_bytes(), b"prior audio")
        self.assertIn("1/5  Check video download failed", self.output.getvalue())
        self.assertIn("age verification", self.output.getvalue())

    def test_login_retry_rechecks_download_before_reusing_audio(self):
        self.fixture()
        link = "https://www.youtube.com/watch?v=example"
        work = pipeline.work_dir(link)
        (work / "audio.webm").write_bytes(b"cached audio")
        verified = json.dumps(dict(title="Demo", channel="Creator", width=1920, height=1080,
                                   formats=[dict(width=3840, height=2160, url="secret")]))
        events = []
        login = self.stack.enter_context(patch.object(browsers, "_youtube_login"))

        def check(cmd, **kwargs):
            if "--cookies" not in cmd:
                events.append("anonymous")
                login.assert_not_called()
                self.assertNotIn("--cookies-from-browser", cmd)
                raise Problem("Sign in to confirm you're not a bot")
            events.append("signed in")
            self.assertIn("--check-formats", cmd)
            self.assertIn("--simulate", cmd)
            fmt = cmd[cmd.index("-f") + 1]
            self.assertLess(fmt.index("[height=1080]"), fmt.index("[height=720]"))
            self.assertNotIn("--cookies-from-browser", cmd)
            self.assertEqual(Path(cmd[cmd.index("--cookies") + 1]), login.call_args.args[1])
            return verified

        def scan(audio, *args, **kwargs):
            events.append("scan")
            self.assertEqual(audio, work / "audio.webm")
            return {"volume": []}

        def render(i, pick, ctx, cfg, memory):
            events.append("render")
            self.assertEqual(ctx["resolution"], 1080)
            args = ctx["fetch"](lambda url, args: args)
            path = Path(args[args.index("--cookies") + 1])
            self.assertEqual(path, login.call_args.args[1])
            self.assertTrue(path.is_file())
            return dict(pick, file="clip.mp4", look="crop", seconds=22)

        pick = dict(start=12, end=34, title="Demo", type="reaction", score=90)
        with patch.object(settings, "load", return_value=dict(settings.DEFAULTS, video_height=1080)), \
                patch.object(media, "run", side_effect=check), patch.object(transfer, "download") as fetch, \
                patch.object(listen, "scan", side_effect=scan), \
                patch.object(highlights, "pick", return_value=[pick]), patch.object(produce, "make", side_effect=render):
            self.assertEqual(cli.main(["clip", link, "--cookies", "firefox"]), 0, self.output.getvalue())
        self.assertEqual(events, ["anonymous", "signed in", "scan", "render"])
        login.assert_called_once()
        self.assertEqual(login.call_args.args[0], "firefox")
        self.assertFalse(login.call_args.args[1].exists())
        fetch.assert_not_called()
        self.assertIn("reusing downloaded audio", self.output.getvalue())
        self.assertFalse((work / "meta.json").exists())

    def test_reuses_combined_download_for_all_clips(self):
        self.fixture()
        audio = pipeline.work_dir("demo") / "audio.webm"
        info = dict(width=1920, height=1080, duration=120, has_audio=True)
        answer = json.dumps([dict(start=4, end=26, score=80), dict(start=54, end=76, score=95)])

        def render(i, pick, ctx, cfg, memory):
            self.assertEqual(ctx["direct"], audio)
            self.assertTrue(audio.is_file())
            return dict(pick, file=f"{i}.mp4", look="crop", seconds=22)

        with patch.object(pipeline, "probe", return_value=info), patch.object(
                brains, "ask", return_value=answer), patch.object(produce, "make", side_effect=render) as make:
            self.assertEqual(cli.main(["clip", "demo"]), 0, self.output.getvalue())
            self.assertEqual(make.call_count, 2)
        self.assertFalse(audio.exists())

    def test_local_file_is_not_downloaded_or_deleted(self):
        root = self.fixture()
        path = root / "My game 😈.mp4"
        path.write_bytes(b"original")
        info = {"duration": 120, "width": 1280, "height": 720, "fps": 30, "has_audio": True}
        pick = dict(start=12, end=34, title="", type="reaction", score=90)
        encoders = []
        def encode(cmd, **kwargs):
            encoders.append(cmd[cmd.index("-c:v") + 1])
            if encoders[-1] == "h264_qsv":
                raise Problem("encoder busy")
            self.assertEqual(cmd[cmd.index("-i") + 1], str(path.resolve()))
            self.assertEqual(cmd[cmd.index("-ss") + 1], "12.000")
            (Path(kwargs["cwd"]) / cmd[-1]).write_bytes(b"render")

        for method in ("metadata", "audio", "video_slice"):
            self.stack.enter_context(patch.object(media, method, side_effect=AssertionError(method)))
        self.stack.enter_context(patch.object(pipeline, "probe", return_value=info))
        self.stack.enter_context(patch.object(produce, "probe", return_value=info))
        self.stack.enter_context(patch.object(pipeline.listen, "scan", return_value={"volume": []}))
        self.stack.enter_context(patch.object(pipeline.highlights, "pick", return_value=[pick]))
        self.stack.enter_context(patch.object(produce, "decode"))
        self.stack.enter_context(patch.object(produce.listen, "transcribe", return_value=([], "en")))
        self.stack.enter_context(patch.object(produce.frame, "plan", return_value=("graph", "crop", None)))
        self.stack.enter_context(patch.object(produce, "run", side_effect=encode))
        self.stack.enter_context(patch.object(produce, "video_encoder", return_value="h264_qsv"))
        self.stack.enter_context(patch.object(produce, "check_image"))
        self.assertEqual(cli.main(["clip", f'"{path}"']), 0, self.output.getvalue())
        self.assertEqual(path.read_bytes(), b"original")
        self.assertEqual(encoders, ["h264_qsv", "libx264"])
        self.assertTrue((root / "out" / path.stem / "01_reaction.mp4").is_file())
        sheet = next((root / "out").rglob("POSTING.md")).read_text(encoding="utf-8")
        self.assertIn(path.name, sheet)
        self.assertNotIn(str(root), sheet)

    def test_claude_settings_failure(self):
        self.fixture()
        result = CompletedProcess([], 1, "", "These settings files did not load\nsettings.json line 4")
        with patch.object(brains.subprocess, "run", return_value=result) as call:
            self.assertEqual(cli.main(["clip", "demo"]), 1)
            self.assertEqual(call.call_count, 1)
        text = self.output.getvalue()
        self.assertIn("settings.json line 4", text)
        self.assertIn("No clips saved", text)
        self.assertNotIn("nothing strong enough", text)

    def test_codex_rejection_switches_once_and_cleans_up(self):
        folder = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        attempts = []

        def execute(cmd, **kwargs):
            if cmd[1:3] == ["debug", "models"]:
                data = {"models": [{"slug": "hidden", "visibility": "hide"},
                                   {"slug": "available", "visibility": "list"}]}
                return CompletedProcess(cmd, 0, json.dumps(data), "")
            out = Path(cmd[cmd.index("--output-last-message") + 1])
            out.touch()
            selected = cmd[cmd.index("-m") + 1] if "-m" in cmd else None
            attempts.append(selected)
            if selected == "available":
                out.write_text("[]")
                return CompletedProcess(cmd, 0, "", "")
            return CompletedProcess(cmd, 1, "", "warning: bad hooks\nERROR: The 'old' model "
                                    "is not supported when using Codex with a ChatGPT account.")

        with patch.object(brains.subprocess, "run", side_effect=execute) as run:
            request = brains.picker("codex", None, folder)
            self.assertEqual(request("first"), "[]")
            self.assertEqual(request("second"), "[]")
            with self.assertRaises(brains.UnsupportedModel):
                brains.picker("codex", "old", folder)("explicit")
            self.assertEqual(attempts, [None, "available", "available", "old"])
            self.assertEqual(run.call_count, 5)
        self.assertFalse(list(folder.glob("codex_reply*")))

    def test_failed_renders_do_not_report_success(self):
        self.fixture()
        answer = '[{"start": 4, "end": 26, "score": 90}]'
        with patch.object(brains, "ask", return_value=answer), patch.object(
            produce, "make", side_effect=RuntimeError("encoder unavailable")
        ):
            self.assertEqual(cli.main(["clip", "demo"]), 1)
        self.assertIn("encoder unavailable", self.output.getvalue())
        self.assertIn("No clips saved", self.output.getvalue())

    def test_analyze_current_ai_and_select_model(self):
        home = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        (home / ".codex").mkdir()
        (home / ".codex" / "config.toml").write_text('model = "gpt-6.3-astra"\n', encoding="utf-8")
        (home / ".claude").mkdir()
        (home / ".claude" / "settings.json").write_text(json.dumps({"model": "sonnet"}), encoding="utf-8")
        (home / ".gemini" / "antigravity-cli").mkdir(parents=True)
        (home / ".gemini" / "antigravity-cli" / "settings.json").write_bytes(
            ("\ufeff" + json.dumps({"model": {"name": "gemini-4-hydrogen-high"}})).encode("utf-8"))
        catalog = {"models": [{"slug": "hidden", "visibility": "hide"},
                              {"slug": "gpt-6.2-astra", "visibility": "list", "display_name": "GPT-6.2 Astra"},
                              {"slug": "gpt-6.1-sol", "visibility": "list", "display_name": "GPT-6.1 Sol"}]}
        with patch.object(Path, "home", return_value=home), patch.dict(
                os.environ, {"CODEX_SANDBOX": "1"}, clear=False), patch.object(
                providers.shutil, "which", side_effect=lambda n: n if n in ("codex", "claude", "agy") else None), patch.object(
                providers.subprocess, "run", return_value=CompletedProcess([], 0, "\ufeff" + json.dumps(catalog), "")):
            os.environ.pop("CODEX_HOME", None)
            os.environ.pop("CLAUDE_CONFIG_DIR", None)
            os.environ.pop("ANTHROPIC_MODEL", None)
            os.environ.pop("ANTIGRAVITY_MODEL", None)
            info = providers.analyze()
            self.assertEqual(info["host"], "codex")
            self.assertEqual(info["active"], "codex")
            self.assertEqual(info["configured"], {
                "agy": "gemini-4-hydrogen-high",
                "claude": "sonnet",
                "codex": "gpt-6.3-astra",
            })
            self.assertEqual(info["effective_model"], "gpt-6.3-astra")
            with patch.object(ui, "choose", side_effect=["2", "0"]):
                picked = ui.select_model("codex", None)
                self.assertEqual(picked, "gpt-6.2-astra")
                self.assertEqual(providers.saved_model("codex"), "gpt-6.2-astra")
                cleared = ui.select_model("codex", picked)
                self.assertIsNone(cleared)
                self.assertIsNone(providers.saved_model("codex"))

    def test_saved_model_applies_to_cli_when_not_overridden(self):
        self.fixture()
        providers.save("codex")
        providers.save_model("codex", "gpt-6.2-astra")
        with patch.object(brains, "choose", return_value="codex"), patch.object(
                brains, "picker", return_value=lambda _: "[]") as mk_picker, patch.object(
                produce, "make", side_effect=lambda i, p, ctx, cfg, mem: dict(
                    p, file=f"{i}.mp4", look="crop", seconds=p["end"] - p["start"])):
            self.assertEqual(cli.main(["clip", "demo", "--keep-audio"]), 0, self.output.getvalue())
            self.assertEqual(mk_picker.call_args.args[:2], ("codex", "gpt-6.2-astra"))
            self.assertEqual(cli.main(["clip", "demo", "--repick", "--model", "gpt-6.1-sol"]), 0, self.output.getvalue())
            self.assertEqual(mk_picker.call_args.args[:2], ("codex", "gpt-6.1-sol"))

    def test_antigravity_cli_models_and_ask(self):
        home = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        (home / ".gemini" / "antigravity-cli").mkdir(parents=True)
        (home / ".gemini" / "antigravity-cli" / "settings.json").write_text(
            json.dumps({"model": "gemini-4-hydrogen-high"}), encoding="utf-8")
        models_out = "Fetching available models...\ngemini-4-hydrogen-high\tGemini 4 Hydrogen (High)\ngemini-4-hydrogen-low\tGemini 4 Hydrogen (Low)\n"
        with patch.object(Path, "home", return_value=home), patch.object(
                providers, "executable", side_effect=lambda n: "agy.exe" if n == "agy" else None), patch.object(
                providers.subprocess, "run", return_value=CompletedProcess([], 0, models_out, "")):
            os.environ.pop("ANTIGRAVITY_MODEL", None)
            self.assertEqual(providers.configured_model("agy"), "gemini-4-hydrogen-high")
            self.assertEqual(providers.available_models("agy"), [
                ("gemini-4-hydrogen-high", "CLI default"),
                ("gemini-4-hydrogen-low", "Gemini 4 Hydrogen (Low)"),
            ])
        with patch.object(providers, "executable", return_value="agy.exe"), patch.object(
                brains.subprocess, "run", return_value=CompletedProcess([], 0, "[]", "")) as call:
            self.assertEqual(brains.ask("agy", "pick moments", "gemini-4-hydrogen-high"), "[]")
            cmd = call.call_args.args[0]
            self.assertEqual(cmd[:5], ["agy.exe", "--model", "gemini-4-hydrogen-high", "--disable-slash-commands", "--output-format"])
            self.assertEqual(cmd[-2:], ["-p", "pick moments"])

    def test_repair_ai_install_offers_antigravity_and_prompts_login_restart(self):
        self.assertEqual(installation.AI_CHOICES, ("codex", "claude", "agy", "opencode"))
        with patch.object(installation, "inspect_install", return_value={"ai": "AI CLI"}), patch.object(
                providers, "installed", return_value=[]), patch.object(
                ui, "choose", side_effect=["1", "3"]) as menu, patch.object(
                installation.subprocess, "run") as run:
            self.assertFalse(installation.ensure(startup=True))
            run.assert_called_once()
            cmd = run.call_args.args[0]
            self.assertIn("https://antigravity.google/cli/install", " ".join(cmd))
            install_rows = menu.call_args_list[1].args[1]
            labels = [row[1] for row in install_rows]
            self.assertIn("Antigravity CLI", labels)
            self.assertNotIn("Gemini", labels)
            self.assertTrue(all(row[2] == "Official installation" for row in install_rows[:-1]))
        text = " ".join(self.output.getvalue().split())
        self.assertIn("agy login", text)
        self.assertIn("restart Kinetiq", text)

    def test_launch_checks_again_even_after_a_cached_match(self):
        cache = Path(self.stack.enter_context(tempfile.TemporaryDirectory())) / "update.json"
        local = dict(version="0.4.3", commit="1" * 40, install_kind="uv_git", repo_dir=None)
        os.environ.pop("KINETIQ_NO_UPDATE_CHECK", None)
        with patch.object(updater, "CACHE_FILE", cache), patch.object(
                updater, "local_info", return_value=local), patch.object(
                updater, "_fetch_text", side_effect=["1" * 40, "2" * 40, 'version = "0.4.3"']) as fetch:
            self.assertFalse(updater.check_on_launch()["available"])
            self.assertEqual(fetch.call_count, 1)
            self.assertTrue(updater.check_on_launch()["available"])
            self.assertEqual(fetch.call_count, 3)

    def test_launch_update_menu(self):
        self.stack.enter_context(patch.dict(sys.modules, {"sc": sc}))
        info = dict(available=True, local_version="0.4.3", remote_version="0.5.0")
        for key in ("1", "2", "3"):
            with self.subTest(key=key), patch.object(updater, "check_on_launch", return_value=info) as check, \
                    patch.object(updater, "apply_update", return_value=0) as apply, \
                    patch.object(installation, "ensure", return_value=True) as ensure, \
                    patch.object(ui, "provider", return_value=None), \
                    patch.object(ui, "choose", side_effect=[key, "q"]) as choose:
                self.assertEqual(kinetiq.menu(), 0)
                check.assert_called_once()
                choices = choose.call_args_list[0].args[1]
                self.assertEqual([(k, label) for k, label, _ in choices],
                                 [("1", "Update"), ("2", "Repair"), ("3", "Quit")])
                self.assertIn("v0.5.0", choose.call_args_list[0].args[0])
                if key == "1":
                    apply.assert_called_once_with(info)
                else:
                    apply.assert_not_called()
                if key == "2":
                    ensure.assert_called_once_with(startup=True)
                    self.assertIs(choose.call_args.args[1], ui.ACTIONS)
                else:
                    ensure.assert_not_called()
                    choose.assert_called_once()

    def test_launch_current_or_offline_goes_straight_to_main_menu(self):
        os.environ.pop("KINETIQ_NO_UPDATE_CHECK", None)
        self.stack.enter_context(patch.dict(sys.modules, {"sc": sc}))
        for result in ({"available": False}, None, TimeoutError()):
            with self.subTest(result=result), patch.object(updater, "check", side_effect=[result]), \
                    patch.object(installation, "ensure", return_value=True), \
                    patch.object(ui, "provider", return_value=None), \
                    patch.object(ui, "choose", return_value="q") as choose:
                self.assertEqual(kinetiq.menu(), 0)
                choose.assert_called_once()
                self.assertIs(choose.call_args.args[1], ui.ACTIONS)

    def test_local_wheel_uses_its_built_revision(self):
        root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        checkout = root / "repo"
        (checkout / ".git").mkdir(parents=True)
        module = root / "kinetiq_cli" / "sc" / "updater.py"
        module.parent.mkdir(parents=True)
        module.with_name("revision.txt").write_text("1" * 40)
        direct = dict(url=checkout.as_uri(), dir_info={})
        with patch.object(updater, "__file__", str(module)), patch.object(
                updater, "_direct_url", return_value=direct), patch.object(updater, "_git_head") as head:
            info = updater.local_info()
        self.assertEqual(info["commit"], "1" * 40)
        self.assertEqual(info["repo_dir"], checkout)
        head.assert_not_called()

    def test_windows_local_update_pulls_then_defers_uv_until_exit(self):
        repo = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        (repo / ".git").mkdir()
        with patch.object(sys, "platform", "win32"), patch.object(
                updater.subprocess, "run") as run, patch.object(
                updater.subprocess, "Popen") as launch, patch.object(sys, "stdout", self.output):
            self.assertEqual(updater.apply_update(dict(install_kind="uv_local", repo_dir=str(repo))), 0)
        run.assert_called_once_with(["git", "-C", str(repo), "pull", "--quiet", "--ff-only"], check=True)
        script = launch.call_args.args[0][-1]
        self.assertLess(script.index(f"Wait-Process -Id {os.getpid()}"), script.index("uv tool upgrade"))
        self.assertNotIn(str(repo), script)

    def test_update_check_detects_new_commit_and_caches(self):
        cache = Path(self.stack.enter_context(tempfile.TemporaryDirectory())) / "update.json"
        local = {"version": "0.4.3", "commit": "1" * 40, "install_kind": "uv_git", "repo_dir": None}
        remote = {"commit": "2" * 40, "version": "0.4.3"}
        with patch.object(updater, "CACHE_FILE", cache), patch.object(
                updater, "local_info", return_value=local), patch.object(
                updater, "remote_info", return_value=remote) as fetch:
            os.environ.pop("KINETIQ_NO_UPDATE_CHECK", None)
            first = updater.check(timeout=1.0)
            second = updater.check(timeout=1.0)
        assert first is not None and second is not None
        self.assertTrue(first["available"])
        self.assertEqual(first["update_cmd"], "uv tool upgrade kinetiq-cli")
        self.assertTrue(second["available"])
        fetch.assert_called_once()

    def test_update_output_shows_versions_without_commit_hashes(self):
        for available, local, remote, message in [
            (False, "0.4.3", "0.4.3", "Kinetiq v0.4.3 is up to date."),
            (False, None, None, "Kinetiq is up to date."),
            (True, "0.4.3", "0.4.3", "A Kinetiq update is available."),
            (True, "0.4.3", "0.5.0", "Update available: v0.5.0 (installed: v0.4.3)"),
        ]:
            info = dict(available=available, local_version=local, remote_version=remote,
                        local_commit="a" * 40, remote_commit="b" * 40 if available else "a" * 40,
                        install_kind="zip", repo_dir=None)
            with self.subTest(message=message), patch.object(updater, "check", return_value=info), \
                    patch.object(sys, "stdout", new_callable=io.StringIO) as out:
                self.assertEqual(updater.run_update(), 0)
                lines = ["Checking GitHub for updates...", message]
                if available:
                    lines.append(f"Download the latest release from {updater.REPO_URL}")
                self.assertEqual(out.getvalue().splitlines(), lines)

    def test_update_check_version_fallback_and_cli_parser(self):
        cache = Path(self.stack.enter_context(tempfile.TemporaryDirectory())) / "update.json"
        local = {"version": "0.4.3", "commit": None, "install_kind": "zip", "repo_dir": None}
        with patch.object(updater, "CACHE_FILE", cache), patch.object(
                updater, "local_info", return_value=local), patch.object(
                updater, "remote_info", return_value={"commit": "a" * 40, "version": "0.5.0"}):
            os.environ.pop("KINETIQ_NO_UPDATE_CHECK", None)
            info = updater.check(timeout=1.0)
            assert info is not None
            self.assertTrue(info["available"])
        with patch.object(updater, "CACHE_FILE", cache), patch.object(
                updater, "local_info", return_value=local), patch.object(
                updater, "remote_info", return_value={"commit": "a" * 40, "version": "0.4.3"}):
            os.environ.pop("KINETIQ_NO_UPDATE_CHECK", None)
            info = updater.check(force=True, timeout=1.0)
            assert info is not None
            self.assertFalse(info["available"])
        with patch.object(updater, "run_update", return_value=0) as run:
            self.assertEqual(cli.main(["update"]), 0)
            run.assert_called_once()
