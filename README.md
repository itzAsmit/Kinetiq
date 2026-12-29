# Kinetiq CLI

**Turn long streams and videos into ready-to-post vertical clips.**

Local-first · Open-source · macOS and Windows

Give Kinetiq a topic, a video link, or a local file. It listens locally, finds the best moments with your AI CLI, and renders 9:16 Shorts/Reels/TikToks with captions and `POSTING.md`. Downloads use 1080p, falling back to 720p when 1080p is unavailable.

![Kinetiq CLI main menu](assets/home_page.png)

## What you need

- **FFmpeg with the `ass` caption filter (libass) + FFprobe** and **Deno or Node.js** (YouTube downloads need a JavaScript runtime)
  - macOS: `brew install ffmpeg-full deno`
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

### macOS caption repair

If a render fails with `No option name near '…ass'` or `No such filter: 'ass'`, FFmpeg may lack caption support. Switching to CPU encoding won't add the missing filter.

On macOS, the menu, **Check & repair**, `kinetiq setup` and `kinetiq clip` check FFmpeg before processing. Kinetiq first tries your current build, then looks for Homebrew's [ffmpeg-full](https://formulae.brew.sh/formula/ffmpeg-full). If the tools or filter are missing, Kinetiq runs `brew install ffmpeg-full` and checks again. It uses the verified build for Kinetiq and its subprocesses without editing your shell profile. If Kinetiq switches builds during rendering, it retries that clip once using the prepared captions.

To check without installing anything, run `kinetiq doctor`. If automatic repair fails, make sure [Homebrew](https://brew.sh/) is on your PATH, then run these commands in Terminal.

```sh
brew install ffmpeg-full
"$(brew --prefix ffmpeg-full)/bin/ffmpeg" -hide_banner -filters | grep -w ass
kinetiq doctor
```

Look for an `ass` row with `V->V`. If Homebrew says the full build is already installed but the row is missing, try `brew reinstall ffmpeg-full`. For a run that already ended with **No clips saved**, rerun the original link after repair.

## Updating

Every time you run `kinetiq` with no arguments, it checks GitHub for updates. If you're up to date or GitHub is unreachable, Kinetiq opens normally. When an update is available, choose one of these options.

1. **Update** installs the latest changes. On Windows, wait for the update to finish after Kinetiq closes, then run `kinetiq` again. ZIP users get a download link.
2. **Repair** checks the current installation, offers to fix missing tools, and continues to the main menu when ready.
3. **Quit** exits without installing anything.

To check and update directly, run

```sh
kinetiq update
```

## Uninstall

```sh
uv tool uninstall kinetiq-cli
```

*(Optional: delete `~/.kinetiq` and `~/Kinetiq` to remove downloaded models, cache, and settings.)*

## How it works

1. **Find streams (optional)** — `find` and `clip --find` search YouTube and check `~/Kinetiq/watchlist.txt` (`twitch:<login>`, `youtube:@handle`, `kick:<name>`) without API keys.
2. **Check video download (`1/5`)** — Tests a sample at 1080p first, then 720p if needed. These are the only accepted download resolutions, measured on the shorter side. The check runs on every retry, even with cached audio. Local files are read in place at their original resolution.
3. **Download audio (`2/5 Audio`)** — Downloads only the audio track once and caches it for re-runs.
4. **Transcribe (`3/5 Transcribe`)** — Runs Whisper `tiny` locally in 10-minute cached blocks and marks loudness spikes and YouTube chat-replay spikes.
5. **Pick moments (`4/5 Rank`)** — Your AI CLI (or `--brain agent`) picks the strongest moments, snaps cuts to clean word boundaries (`15–59s`), and keeps the best clips (`min_score: "auto"` keeps the top pick and filters extras to 75%+ of the top score).
6. **Render HD clips (`5/5 Render`)** — Fetches selected sections or reuses one video for all clips, verifies the resolution with `ffprobe`, syncs audio, adds word-by-word captions (Romanized Hinglish for Hindi by default), frames 9:16 (`stack`, `crop`, or `blur`), adds a title bar, levels audio to `-14 LUFS`, and encodes MP4s (auto GPU with CPU fallback).

![Finding streams in Kinetiq](assets/find_stream.png)

## Architecture

![Architecture diagram](assets/diagram.png)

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

- **`find` flags**: `--topic`, `--keywords`, `--count` (default `8`), `--when hour|today|week|month`, `--search`, `--cookies`, `--cookies-file`
- **`clip` flags**: `--topic`, `--keywords`, `--focus`, `--clips` (default `3`), `--find`, `--count` (default `5`), `--when`, `--search`, `--brain auto|agy|claude|codex|opencode|agent`, `--model`, `--section A-B`, `--new-only`, `--layout auto|stack|crop|blur`, `--cam x,y,w,h`, `--min`, `--max`, `--language`, `--parallel` (default `2`), `--fast` / `--cpu`, `--repick`, `--keep-audio`, `--download-mode`, `--cookies`, `--cookies-file`

### Download options

| Mode | Behavior |
|---|---|
| `auto` (default) | Usually fetches selected sections. Prefers one file for small recordings (up to 200 MiB), a resumable partial, or clips covering at least a third of a recording. If both section attempts fail, it can try one file for all clips. Automatic full video downloads are capped at 2 GiB. |
| `full` | Downloads one video for all clips without the 2 GiB cap. Useful when remote seeking fails. Check free space for long recordings. |
| `sections` | Fetches the selected sections and skips the full video fallback. Live video always uses this mode. |

```sh
kinetiq clip "URL" --topic "GTA 6" --download-mode full
```

Kinetiq lets active transfers finish and stops a transfer after 45 seconds without progress. Rerun with the **same URL**, including its query string, to reuse cached work. Audio and full video transfers resume when the format and server support it. Interrupted FFmpeg sections restart individually. Completed sections remain available until all selected clips render successfully.

### Optional YouTube login

Kinetiq tries each YouTube video anonymously first, even with `--cookies` or `--cookies-file`. It ignores external yt-dlp configuration files. If YouTube blocks access, Kinetiq retries the blocked step once with the login you supplied and reuses it for that video. Successful anonymous downloads never read your browser profile or cookie file.

If you haven't supplied a login, an interactive single-video run offers **Use browser login**, **Use cookies.txt**, another anonymous attempt or a local file. Complete any verification YouTube requests in your browser. Slow transfers, unavailable resolutions and HTTP 429 rate limits do not trigger a login.

On Windows, you can leave the browser open for the anonymous attempt. If Kinetiq asks for a login and the browser locks its cookies, fully exit that browser and press **R** to retry with the same profile. Once Kinetiq has read the profile you can reopen the browser.

```sh
kinetiq clip "URL" --cookies chrome
kinetiq clip "URL" --cookies "chrome:Profile 1"
kinetiq clip "URL" --cookies-file "C:\Private\cookies.txt"
```

Choose either a browser profile or a Netscape-format file. For YouTube, Kinetiq copies only YouTube cookies to a private temporary file. It removes the copy on completion, error or Ctrl+C and leaves your original file unchanged. Keep cookies private and out of your project folder. A login cannot guarantee that YouTube will allow a download.

## Settings & folders

- `~/Kinetiq/settings.json` — override any key from [scripts/sc/settings.py](scripts/sc/settings.py), e.g. `"download_mode": "auto"`, `"caption_model": "small"`, `"hinglish": false`, `"crf": 18`, `"clips": 4`. The default `"video_height": 1080` also applies to older settings of `null` or higher limits. A 720 ceiling selects only 720p.
- `~/Kinetiq/watchlist.txt` — creators to watch during `find`.
- `~/Kinetiq/.cache/` — cached audio, transcripts, and AI picks (re-running the same URL resumes after the download check).
- `KINETIQ_HOME` — overrides both the data and output folders. (Upgrading from FrameNexus or ClipKit reuses existing folders automatically.)

## Install as an AI coding skill

Download `kinetiq.zip` (don't unzip it) and paste this into Antigravity CLI, Claude Code, Codex, or OpenCode:

> Install the skill in kinetiq.zip from my Downloads folder. Unzip it so the folder `kinetiq` sits in my skills folder: `~/.claude/skills/` for Claude Code, `~/.codex/skills/` for Codex, `~/.gemini/skills/` for Antigravity CLI, `~/.config/opencode/skills/` for OpenCode. If my app has no skills folder, put it in my home folder. Then read SKILL.md inside it, run its setup until it prints READY (install anything it says is missing, the official way), and run `find --topic "GTA 6"` and tell me what it found.

## Good to know

- Watch every clip before posting and only clip creators who allow it.

## Author

Created by **Asmit Biswas**.
