# Kinetiq CLI

**Turn long streams and videos into ready-to-post vertical clips.**

Local-first · Open-source · macOS and Windows

Give Kinetiq a topic, a video link, or a local file. It listens locally, finds the best moments with your AI CLI, downloads only the clip windows in the best available HD quality, and renders 9:16 Shorts/Reels/TikToks with captions and `POSTING.md`.

![Kinetiq CLI main menu](assets/home_page.png)

## What you need

- **FFmpeg + FFprobe** and **Deno or Node.js** (YouTube downloads need a JavaScript runtime)
  - macOS: `brew install ffmpeg deno`
  - Windows: `winget install Gyan.FFmpeg` and `winget install DenoLand.Deno`
- **Latest version of Python**
- **One AI CLI** (optional for search-only or `--brain agent`): **Antigravity CLI (`agy`)**, **Claude Code**, **Codex**, or **OpenCode**
- **3 GB free disk space**

## Installation

If you don't have **Git** or **uv** installed yet, install them first and open a new terminal:

- **macOS**: `brew install git uv`
- **Windows**: `winget install Git.Git` and `winget install astral-sh.uv`

Then install `kinetiq` globally:

```sh
uv tool install git+https://github.com/itzAsmit/Kinetiq.git
uv tool update-shell
kinetiq
```

*No `uv` or `git`?* Download the repo ZIP from GitHub, extract it, open a terminal in that folder, and run `python scripts/kinetiq.py setup` followed by `python scripts/kinetiq.py` (`python3` on macOS/Linux).

On first launch, Kinetiq checks your tools, builds `~/.kinetiq`, downloads the Whisper and face models, and lets you pick your AI CLI. Use **Repair** if anything is missing.

## Updating

Kinetiq automatically notifies you on launch when a newer version is available on GitHub. To update:

```sh
uv tool upgrade kinetiq-cli
```

## Uninstall

```sh
uv tool uninstall kinetiq-cli
```

*(Optional: delete `~/.kinetiq` and `~/Kinetiq` to remove downloaded models, cache, and settings.)*

## How it works

1. **Find streams (optional)** — `find` and `clip --find` search YouTube and check `~/Kinetiq/watchlist.txt` (`twitch:<login>`, `youtube:@handle`, `kick:<name>`) without API keys.
2. **Check video download (`1/5`)** — Tests a small sample of the best available HD video before downloading audio or transcribing. The check runs again on every retry, even with cached audio. If YouTube requires verification, the interactive menu offers a browser login at this step. Local files are checked in place.
3. **Download audio (`2/5 Audio`)** — Downloads only the audio track once and caches it for re-runs.
4. **Transcribe (`3/5 Transcribe`)** — Runs Whisper `tiny` locally in 10-minute cached blocks and marks loudness spikes and YouTube chat-replay spikes.
5. **Pick moments (`4/5 Rank`)** — Your AI CLI (or `--brain agent`) picks the strongest moments, snaps cuts to clean word boundaries (`15–59s`), and keeps the best clips (`min_score: "auto"` keeps the top pick and filters extras to 75%+ of the top score).
6. **Render HD clips (`5/5 Render`)** — Fetches each clip window at the locked HD resolution (verified with `ffprobe`), syncs audio, adds word-by-word captions (Romanized Hinglish for Hindi by default), frames 9:16 (`stack`, `crop`, or `blur`), adds a title bar, levels audio to `-14 LUFS`, and encodes MP4s (auto GPU with CPU fallback).

![Finding streams in Kinetiq](assets/find_stream.png)

## Output files

Saved to `~/Downloads/Kinetiq Outputs/<video title>/`:

- `01_<title>.mp4`, `02_<title>.mp4`, ... — 9:16 vertical clips (`1080×1920`, up to `60 fps`)
- `POSTING.md` — ready-to-paste titles, captions, hashtags, and timestamps
- `clips.json` — clip scores, layout, sync confidence, and source resolution
- `checks/<clip>.jpg` — 3-frame preview image per clip

![Clip generation and output summary](assets/post_generation.png)

## Commands

Run `kinetiq` (or `python scripts/kinetiq.py` from a cloned repo) to open the main menu:

- **`1` · Clip a video or stream** — Paste a URL or local file path, choose clip count and optional AI focus
- **`2` · Find streams** — Search by topic and number of streams
- **`3` · Find and clip** — Search by topic and render clips automatically
- **`4` · Change model** — Switch your saved AI CLI (`Antigravity CLI`, `Claude`, `Codex`, `OpenCode`) and pick any available model
- **`5` · Check & repair** — Check tools, Whisper models, GPU, and hardware encoder (or install missing items)
- **`Q` · Quit** — Exit Kinetiq

Use `↑` / `↓` and `Enter`, or press `1`–`5` / `Q`.

### Skip the menu (optional CLI)

```sh
kinetiq doctor
kinetiq update
kinetiq find --topic "Valorant"
kinetiq clip "URL_OR_FILE" --topic "GTA 6" --clips 3
kinetiq clip --find --topic "Fortnite" --count 5
```

- **`find` flags**: `--topic`, `--keywords`, `--count` (default `8`), `--when hour|today|week|month`, `--search`, `--cookies`
- **`clip` flags**: `--topic`, `--keywords`, `--focus`, `--clips` (default `3`), `--find`, `--count` (default `5`), `--when`, `--search`, `--brain auto|agy|claude|codex|opencode|agent`, `--model`, `--section A-B`, `--new-only`, `--layout auto|stack|crop|blur`, `--cam x,y,w,h`, `--min`, `--max`, `--language`, `--parallel` (default `2`), `--fast` / `--cpu`, `--repick`, `--keep-audio`, `--cookies`

### Use a browser login

If YouTube requests verification, select **Use browser login** and choose the profile that can play the video. Kinetiq lists detected browser profiles. Finding a profile does not confirm that you're signed in. You can also run `kinetiq doctor` to see the detected browsers.

On Windows, **exit chrome completely** after signing in so yt-dlp can read its cookies. If the browser was open when you tried, close it and press **R** to retry with the same profile.

```sh
kinetiq clip "URL" --cookies chrome
kinetiq clip "URL" --cookies "chrome:Profile 1"
```

Use the second form to select a specific profile folder when you have several. Kinetiq passes the selected profile to yt-dlp for this job only. It does not save the login or your selection.

## Settings & folders

- `~/Kinetiq/settings.json` — override any key from [scripts/sc/settings.py](scripts/sc/settings.py), e.g. `"video_height": null` (best HD, default) or `1080`, `"caption_model": "small"`, `"hinglish": false`, `"crf": 18`, `"clips": 4`.
- `~/Kinetiq/watchlist.txt` — creators to watch during `find`.
- `~/Kinetiq/.cache/` — cached audio, transcripts, and AI picks (re-running the same URL resumes after the download check).
- `KINETIQ_HOME` — overrides both the data and output folders. (Upgrading from FrameNexus or ClipKit reuses existing folders automatically.)

## Install as an AI coding skill

Download `kinetiq.zip` (don't unzip it) and paste this into Antigravity CLI, Claude Code, Codex, or OpenCode:

> Install the skill in kinetiq.zip from my Downloads folder. Unzip it so the folder `kinetiq` sits in my skills folder: `~/.claude/skills/` for Claude Code, `~/.codex/skills/` for Codex, `~/.gemini/skills/` for Antigravity CLI, `~/.config/opencode/skills/` for OpenCode. If my app has no skills folder, put it in my home folder. Then read SKILL.md inside it, run its setup until it prints READY (install anything it says is missing, the official way), and run `find --topic "GTA 6"` and tell me what it found.

## Good to know

- Watch every clip before posting and only clip creators who allow it.
- If YouTube asks for verification, interactive mode lets you retry, use `--cookies` for that job only, or switch to a local file.

## Author

Created by **Asmit Biswas**.
