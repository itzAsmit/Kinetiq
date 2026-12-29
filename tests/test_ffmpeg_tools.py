"""Exercise macOS repair without modifying the host installation."""

import os
import subprocess
import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch

from scripts.sc import ffmpeg_tools as tools, produce
from scripts.sc.common import Problem


ASS = " .. ass               V->V       Render ASS subtitles using libass."
OTHER = " ... subtitles         V->V       Render subtitles using libass."
ERROR = Problem("ffmpeg failed: [AVFilterGraph] No option name near '01_panic.ass' | "
                "Error parsing filterchain '[framed]ass=01_panic.ass[subbed]'")


class FFmpegTests(unittest.TestCase):
    def setUp(self):
        self.prefix = Path.cwd() / "test homebrew" / "ffmpeg-full"
        self.folder = str(self.prefix / "bin")
        self.installed = False
        self.filters = OTHER
        self.full_filters = ASS
        self.installs = 0
        for mock in (patch.dict(os.environ, {"PATH": "original"}),
                     patch.object(tools, "IS_MAC", True),
                     patch.object(tools.shutil, "which", side_effect=self.which),
                     patch.object(tools.subprocess, "run", side_effect=self.run_tool),
                     patch.object(produce, "say")):
            mock.start()
            self.addCleanup(mock.stop)

    def which(self, name, path=None):
        if name == "brew":
            return "brew"
        if (path or os.environ["PATH"]).split(os.pathsep)[0] == self.folder:
            return str(self.prefix / "bin" / name) if self.installed else None
        return name

    def run_tool(self, cmd, **kwargs):
        self.assertTrue(kwargs["check"])
        if cmd == ["brew", "--prefix", "ffmpeg-full"]:
            output = str(self.prefix) + "\n"
        elif cmd == ["brew", "install", "ffmpeg-full"]:
            self.installs += 1
            self.installed = True
            output = ""
        else:
            self.assertEqual(cmd[1:], ["-hide_banner", "-filters"])
            output = self.filters if cmd[0] == "ffmpeg" else self.full_filters
        return subprocess.CompletedProcess(cmd, 0, stdout=output)

    def test_healthy_build_is_left_alone(self):
        self.filters = ASS
        self.assertIsNone(tools.check(repair=True))
        self.assertEqual(self.installs, 0)
        self.assertEqual(os.environ["PATH"], "original")

    def test_diagnostic_detects_missing_filter_without_installing(self):
        self.assertIn("ass caption filter", tools.check())
        self.assertEqual(self.installs, 0)
        self.installed = True
        self.assertIsNone(tools.check())
        self.assertEqual(self.installs, 0)
        self.assertTrue(os.environ["PATH"].startswith(self.folder + os.pathsep))

    def test_missing_tools_are_installed_and_rechecked(self):
        def missing(name, path=None):
            if name == "brew" or path or self.installed:
                return self.which(name, path)
        with patch.object(tools.shutil, "which", side_effect=missing):
            self.assertIsNone(tools.check(repair=True))
            self.assertIsNone(tools.check(repair=True))
        self.assertEqual(self.installs, 1)

    def test_failed_verification_keeps_original_path(self):
        self.full_filters = OTHER
        self.assertIn("brew reinstall", tools.check(repair=True))
        self.assertEqual(self.installs, 1)
        self.assertEqual(os.environ["PATH"], "original")

    def test_no_brew_and_failed_install_have_actionable_errors(self):
        with patch.object(tools.shutil, "which", return_value=None):
            self.assertIn("Install Homebrew", tools.check(repair=True))
        with patch.object(tools.subprocess, "run", side_effect=[
                subprocess.CompletedProcess([], 0, stdout=OTHER),
                subprocess.CalledProcessError(1, "brew"),
                subprocess.CalledProcessError(1, "brew")]):
            self.assertIn("Homebrew failed", tools.check(repair=True))

    def test_non_mac_does_not_install(self):
        with patch.object(tools, "IS_MAC", False):
            self.assertIn("libass", tools.check(repair=True))
        self.assertEqual(self.installs, 0)

    def test_render_retries_same_encoder_once_after_repair(self):
        for enc in ("h264_videotoolbox", "libx264"):
            with self.subTest(enc=enc), patch.dict(os.environ, {"PATH": "original"}):
                encode = Mock(side_effect=[ERROR, None])
                produce._encode_with_retry(encode, enc, {})
                self.assertEqual(encode.call_args_list, [call(enc), call(enc)])
        self.assertEqual(self.installs, 1)

    def test_persistent_filter_error_never_falls_back_to_cpu(self):
        encode = Mock(side_effect=ERROR)
        with self.assertRaises(Problem):
            produce._encode_with_retry(encode, "h264_videotoolbox", {})
        self.assertEqual(encode.call_count, 2)
        self.assertEqual(self.installs, 1)

    def test_bad_graph_on_healthy_build_does_not_trigger_install(self):
        self.filters = ASS
        encode = Mock(side_effect=ERROR)
        with self.assertRaises(Problem):
            produce._encode_with_retry(encode, "h264_videotoolbox", {})
        self.assertEqual(encode.call_count, 1)
        self.assertEqual(self.installs, 0)

    def test_encoder_fallback_does_not_install(self):
        encode = Mock(side_effect=[Problem("encoder failed"), None])
        ctx = {}
        produce._encode_with_retry(encode, "h264_videotoolbox", ctx)
        self.assertEqual(encode.call_args_list, [call("h264_videotoolbox"), call("libx264")])
        self.assertFalse(ctx["fast"])
        self.assertEqual(self.installs, 0)
