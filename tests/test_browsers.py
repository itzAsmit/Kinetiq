"""Browser detection and login selection use only synthetic profiles."""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.sc import browsers, cli, discover, media, terminal


class BrowserTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        for mock in (patch.object(Path, "home", return_value=self.home),
                     patch.object(sys, "platform", "win32"),
                     patch.dict(os.environ, {"LOCALAPPDATA": str(self.home / "Local"),
                                             "APPDATA": str(self.home / "Roaming"),
                                             "XDG_CONFIG_HOME": str(self.home / "config")})):
            mock.start()
            self.addCleanup(mock.stop)

    def store(self, name):
        path = self.home / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()

    def test_windows_discovery_only_checks_profile_files(self):
        self.store("Local/imput/Helium/User Data/Default/Network/Cookies")
        self.store("Local/Google/Chrome/User Data/Profile 2/Cookies")
        self.store("Local/Microsoft/Edge/User Data/Default/Network/Cookies")
        self.store("Roaming/Mozilla/Firefox/Profiles/user.default-release/cookies.sqlite")
        self.store("Local/Vivaldi/User Data/Default/Preferences")
        self.store("Local/imput/Helium/User Data/Guest Profile/Network/Cookies")
        with patch.object(Path, "open", side_effect=AssertionError("opened browser data")):
            found = browsers.detected()
        self.assertEqual({name: [p.name for p in paths] for name, paths in found.items()},
                         {"chrome": ["Profile 2"], "edge": ["Default"],
                          "firefox": ["user.default-release"], "helium": ["Default"]})

    def test_helium_login_is_one_argument_for_clips_and_search(self):
        self.store("Local/imput/Helium/User Data/Default/Network/Cookies")
        expected = "chromium:" + str(self.home / "Local/imput/Helium/User Data/Default")
        url = "https://youtu.be/example"
        parser = cli.parser()
        opts = parser.parse_args(["clip", url, "--cookies", "helium"])
        self.assertEqual(browsers.cookie_spec(opts.cookies), expected)
        opts = parser.parse_args(["find", "--topic", "game", "--cookies", "helium:Default"])
        with patch.object(discover, "run", return_value="{}") as listing, patch.object(
                browsers, "_youtube_login") as login:
            discover.youtube("game", "week", cookies=opts.cookies)
        login.assert_not_called()
        self.assertNotIn("--cookies-from-browser", listing.call_args.args[0])
        self.assertNotIn("--cookies", listing.call_args.args[0])
        self.assertNotIn("--cookies-from-browser", media.ytdlp_args(url))
        self.assertEqual(browsers.cookie_spec("firefox"), "firefox")

    def test_choose_exact_profile_and_reject_stale_or_arbitrary_paths(self):
        self.store("Local/imput/Helium/User Data/Default/Network/Cookies")
        self.store("Local/imput/Helium/User Data/Profile 1/Network/Cookies")
        with patch.object(terminal, "choose", return_value="2") as choose, patch.object(
                terminal.console, "print"):
            selected = terminal.choose_browser()
        self.assertEqual(choose.call_args.args[1][1][1], "Helium · Profile 1")
        self.assertEqual(selected, "helium:Profile 1")
        self.assertEqual(browsers.cookie_spec(selected),
                         "chromium:" + str(self.home / "Local/imput/Helium/User Data/Profile 1"))
        for invalid in ("helium", "helium:Profile 3", "helium:../Default", "unknown"):
            with self.assertRaises(ValueError):
                browsers.cookie_spec(invalid)

    def test_no_profiles_do_not_fall_back_to_another_browser(self):
        self.assertEqual(browsers.detected(), {})
        with patch.object(terminal, "choose") as choose, patch.object(terminal.console, "print"):
            self.assertIsNone(terminal.choose_browser())
        choose.assert_not_called()
        with self.assertRaisesRegex(ValueError, "No matching Helium"):
            browsers.cookie_spec("helium")

    def test_macos_and_linux_locations(self):
        for platform, base in (("darwin", "Library/Application Support"), ("linux", "config")):
            self.store(f"{base}/net.imput.helium/Default/Cookies")
            with patch.object(sys, "platform", platform):
                self.assertEqual(browsers.cookie_spec("helium"),
                                 "chromium:" + str(self.home / base / "net.imput.helium/Default"))
