"""Find the biggest recent streams for a topic. No API keys:
  1. YouTube search, filtered to long videos from the chosen time window, sorted by views.
  2. The user's watchlist (~/Kinetiq/watchlist.txt): each creator's newest matching video.
"""

import base64
import json
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

from . import media
from .common import DATA, Problem, run, say

WHEN = {"hour": 1, "today": 2, "week": 3, "month": 4}
SORT_BY_VIEWS = 3
LONG = 2  # YouTube's "over 20 minutes" duration filter


def _search_filter(when):
    """YouTube's `sp` search parameter (a tiny protobuf): sort by views + date + long."""
    inner = bytes([0x08, WHEN.get(when, 2), 0x18, LONG])
    raw = bytes([0x08, SORT_BY_VIEWS, 0x12, len(inner)]) + inner
    return base64.b64encode(raw).decode()


def _query(page, args, *, limit=None, url=None):
    listing = ["--flat-playlist", "--playlist-end", str(limit)] if limit else []
    try:
        return json.loads(run(["yt-dlp", *listing, "-J", *args, url or page], timeout=150))
    except Problem as exc:
        raise media.friendly(exc, page) from None


def _listing(url, limit, fetch):
    try:
        return fetch(_query, limit=limit).get("entries") or []
    except (Problem, ValueError) as exc:
        say(f"could not read {url} ({exc})", "warn")
        return []


def youtube(query, when, limit=20, cookies=None):
    url = ("https://www.youtube.com/results?search_query=" + urllib.parse.quote_plus(query)
           + "&sp=" + urllib.parse.quote(_search_filter(when)))
    found = []
    with media.download_session(url, cookies) as fetch:
        entries = _listing(url, limit, fetch)
    for e in entries:
        if not e.get("id") or e.get("ie_key", "Youtube") not in ("Youtube", None):
            continue
        found.append({
            "url": f"https://www.youtube.com/watch?v={e['id']}", "platform": "youtube",
            "name": e.get("channel") or e.get("uploader") or "?", "title": e.get("title") or "",
            "views": e.get("view_count") or 0, "seconds": e.get("duration") or 0,
            "live": e.get("live_status") == "is_live", "from": "youtube search"})
    return found


def watchlist_entries(topic):
    path = DATA / "watchlist.txt"
    if not path.exists():
        return []
    out = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        who, _, only = line.partition("|")
        if only.strip() and topic and only.strip().lower() not in topic.lower():
            continue
        platform, _, handle = who.strip().partition(":")
        if platform in ("twitch", "youtube", "kick") and handle.strip():
            out.append((platform, handle.strip()))
    return out


def _newest(platform, handle, words, max_age_h, cookies):
    if platform == "twitch":
        page = f"https://www.twitch.tv/{handle}/videos?filter=archives&sort=time"
    elif platform == "youtube":
        page = f"https://www.youtube.com/{handle if handle.startswith('@') else '@' + handle}/streams"
    else:
        page = f"https://kick.com/{handle}/videos"
    with media.download_session(page, cookies) as fetch:
        return _newest_video(platform, page, words, max_age_h, fetch)


def _newest_video(platform, page, words, max_age_h, fetch):
    for e in _listing(page, 4, fetch):
        title = e.get("title") or ""
        if words and not any(w in title.lower() for w in words):
            continue
        url = e.get("url") or e.get("webpage_url") or ""
        if not url.startswith("http"):
            url = f"https://www.youtube.com/watch?v={e.get('id')}"
        try:
            full = fetch(_query, url=url)
        except (Problem, ValueError):
            continue
        when = full.get("timestamp") or full.get("release_timestamp") or 0
        if when and time.time() - when > max_age_h * 3600:
            return None
        return {"url": url, "platform": platform,
                "name": full.get("channel") or full.get("uploader") or handle, "title": title,
                "views": full.get("view_count") or full.get("concurrent_view_count") or 0,
                "seconds": full.get("duration") or 0,
                "live": full.get("live_status") == "is_live", "from": "watchlist"}
    return None


def find(topic, words, cfg, count=5, search=None, cookies=None):
    """Biggest first, at most one per creator, titles must match the topic words."""
    query = search or " ".join(x for x in (topic, cfg["search_suffix"]) if x)
    say(f'searching YouTube for "{query}" ({cfg["search_when"]})...', "step")
    found = youtube(query, cfg["search_when"], cookies=cookies)
    people = watchlist_entries(topic)
    if people:
        say(f"checking {len(people)} creator(s) on your watchlist...", "step")
        with ThreadPoolExecutor(max_workers=6) as pool:
            found += [r for r in pool.map(
                lambda p: _newest(p[0], p[1], words, cfg["max_age_hours"], cookies), people) if r]
    best = {}
    for item in found:
        if words and not any(w in item["title"].lower() for w in words):
            continue
        key = item["name"].lower()
        if key not in best or item["views"] > best[key]["views"]:
            best[key] = item
    return sorted(best.values(), key=lambda s: -s["views"])[:count]
