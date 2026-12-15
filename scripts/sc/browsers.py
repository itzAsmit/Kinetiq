"""Find local browser profiles without opening their cookie stores."""

import os
import sys
from pathlib import Path


# These are yt-dlp browser names, except Helium, which uses Chromium's reader.
SUPPORTED = ("brave", "chrome", "chromium", "edge", "firefox", "helium", "opera",
             "safari", "vivaldi", "whale")


def _roots():
    home = Path.home()
    if sys.platform == "win32":
        local = Path(os.environ.get("LOCALAPPDATA") or home / "AppData/Local")
        roaming = Path(os.environ.get("APPDATA") or home / "AppData/Roaming")
        return {
            "brave": [local / "BraveSoftware/Brave-Browser/User Data"],
            "chrome": [local / "Google/Chrome/User Data"],
            "chromium": [local / "Chromium/User Data"],
            "edge": [local / "Microsoft/Edge/User Data"],
            "firefox": [roaming / "Mozilla/Firefox/Profiles",
                        local / "Packages/Mozilla.Firefox_n80bbvh6b1yt2/LocalCache/Roaming/Mozilla/Firefox/Profiles"],
            "helium": [local / "imput/Helium/User Data"],
            "opera": [roaming / "Opera Software/Opera Stable"],
            "vivaldi": [local / "Vivaldi/User Data"],
            "whale": [local / "Naver/Naver Whale/User Data"],
        }
    if sys.platform == "darwin":
        base = home / "Library/Application Support"
        return {
            "brave": [base / "BraveSoftware/Brave-Browser"],
            "chrome": [base / "Google/Chrome"],
            "chromium": [base / "Chromium"],
            "edge": [base / "Microsoft Edge"],
            "firefox": [base / "Firefox/Profiles"],
            "helium": [base / "net.imput.helium"],
            "opera": [base / "com.operasoftware.Opera"],
            "safari": [home / "Library/Cookies",
                       home / "Library/Containers/com.apple.Safari/Data/Library/Cookies"],
            "vivaldi": [base / "Vivaldi"],
            "whale": [base / "Naver/Whale"],
        }
    base = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
    return {
        "brave": [base / "BraveSoftware/Brave-Browser"],
        "chrome": [base / "google-chrome"],
        "chromium": [base / "chromium"],
        "edge": [base / "microsoft-edge"],
        "firefox": [base / "mozilla/firefox", home / ".mozilla/firefox",
                    home / "snap/firefox/common/.mozilla/firefox",
                    home / ".var/app/org.mozilla.firefox/config/mozilla/firefox",
                    home / ".var/app/org.mozilla.firefox/.mozilla/firefox"],
        "helium": [base / "net.imput.helium"],
        "opera": [base / "opera"],
        "vivaldi": [base / "vivaldi"],
        "whale": [base / "naver-whale"],
    }


def _has_store(profile):
    return (profile / "Network/Cookies").is_file() or (profile / "Cookies").is_file()


def _profiles(name, root):
    if name == "safari":
        if (root / "Cookies.binarycookies").is_file():
            yield root
    elif name == "opera":
        # yt-dlp treats Opera as a single browser directory.
        if _has_store(root) or _has_store(root / "Default"):
            yield root
    elif name == "firefox":
        for path in sorted(root.glob("*/cookies.sqlite")):
            if path.is_file():
                yield path.parent
    else:
        for path in [root / "Default", *sorted(root.glob("Profile *"))]:
            if _has_store(path):
                yield path


def detected():
    """Only show profiles yt-dlp can locate. A profile does not imply a login."""
    found = {}
    for name, roots in _roots().items():
        for root in roots:
            try:
                for profile in _profiles(name, root):
                    found.setdefault(name, []).append(profile)
            except OSError:
                # A protected or unavailable directory should not hide other browsers.
                continue
    return found


def cookie_spec(value):
    """Resolve a menu or CLI choice to a single --cookies-from-browser argument."""
    name, sep, profile = value.partition(":")
    name = name.lower()
    if name not in SUPPORTED:
        raise ValueError("Choose a supported browser: " + ", ".join(SUPPORTED))
    if not sep and name != "helium":
        # Preserve yt-dlp's own default profile lookup for existing CLI commands.
        return name
    paths = detected().get(name, [])
    if sep:
        paths = [path for path in paths if path.name == profile]
    if not paths or name in ("safari", "opera"):
        raise ValueError(f"No matching {name.capitalize()} profile. Open the browser and sign in first.")
    if len(paths) != 1:
        raise ValueError(f"Choose a {name.capitalize()} profile, e.g. --cookies \"{name}:{paths[0].name}\".")
    reader = "chromium" if name == "helium" else name
    return f"{reader}:{paths[0]}"
