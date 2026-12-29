---
name: kinetiq
author: Asmit Biswas
description: Turns long livestreams and videos into ready-to-post vertical clips (TikTok, Reels, YouTube Shorts) on any topic or game (GTA 6, Valorant, Fortnite, Minecraft, chess, podcasts...). Finds the biggest recent streams for a topic, listens to the whole stream locally (Whisper), marks where the streamer got loud and where chat exploded, has an AI pick the moments that will go viral, then cuts 9:16 clips with the facecam on top and gameplay below, a title bar, word-by-word captions, and a POSTING.md with a caption and hashtags per clip. Free and local, no API keys; works on macOS and Windows from Antigravity CLI, Claude Code, Codex or OpenCode. Use when someone wants to clip streams or streamers, make Shorts/TikToks from a VOD or long video, run a clipping side hustle or clipping campaign, or says "clip this stream", "find the best moments", "make clips of <streamer>'s <game> stream".
---

# Kinetiq

Long streams in, vertical clips out. **You run everything; the user only gives a topic or links.**

`SKILL_DIR` = the folder this file is in. Every command is:

- macOS / Linux: `python3 "SKILL_DIR/scripts/kinetiq.py" <command> ...`
- Windows: `python "SKILL_DIR\scripts\kinetiq.py" <command> ...` (or `py` if `python` is missing)

Below, `kinetiq` is short for that.

Clips are saved in `~/Downloads/Kinetiq Outputs/<video title>/`. Repeated titles get numbered folders. Windows uses the configured Downloads folder. An explicit `KINETIQ_HOME` overrides both the output and data roots.

## 0. First time on a computer

1. Run `kinetiq setup` and wait for **READY**. It checks for ffmpeg, a JavaScript runtime (deno or node; YouTube downloads need one) and disk space. It then builds a private Python environment in `~/.kinetiq`, installs Whisper, OpenCV, Pillow and yt-dlp, and downloads two Whisper models (~220 MB) and a face model (0.2 MB).
2. If something is MISSING, install it the official way, then open a new terminal and run setup again. Ask the user before anything that needs an admin password.
   - macOS: `brew install ffmpeg-full deno`. Setup and clipping automatically look for Homebrew's full build and install it if FFmpeg, FFprobe or the `ass` caption filter is missing. Kinetiq selects the verified build without editing shell profiles.
   - Windows: `winget install Gyan.FFmpeg` and `winget install DenoLand.Deno`
3. `kinetiq doctor` checks the install without installing anything. For `No option name near '…ass'` or `No such filter: 'ass'` on macOS, verify `"$(brew --prefix ffmpeg-full)/bin/ffmpeg" -hide_banner -filters | grep -w ass` shows an `ass` video filter. If the installed full build lacks it, run `brew reinstall ffmpeg-full` and check again. Retry the original command if the previous run already exited.

## 1. What happens to each stream

1. **Audio only.** The stream's full audio is downloaded (a 4-hour stream is about 250 MB). The video isn't downloaded yet.
2. **Listen (local, free).**
   - Whisper `tiny` transcribes everything, in 10-minute blocks that are cached.
   - The volume of every second is measured. Shouting and laughing show up as spikes.
   - On YouTube replays, the chat replay shows how fast chat was moving.
3. **Pick.** The transcript is split into 10-minute parts and each part is marked with `<<VOLUME +N dB>>` and `<<CHAT Nx>>`. An AI reads every part and returns the strongest moments: `reaction`, `skill`, `funny`, `reveal`, `take`, `tip` and `story`. Each comes with a title bar, a caption, hashtags and a 1-100 score. The cut points are snapped to clean word boundaries, and the best N per stream are kept.
4. **Make each clip.**
   - Kinetiq downloads 1080p, falling back to 720p only when 1080p is unavailable. Auto mode chooses sections or one reusable video (up to 2 GiB) for the selected clips. Live streams use sections.
   - It's synced to the stream audio by matching the sound.
   - Captions are re-transcribed with Whisper `base` and shown word by word.
   - The frame becomes 9:16, with the look chosen automatically:
     - **stack**: facecam on top, gameplay below (a small face in a corner)
     - **crop**: follows the face (podcast, just chatting, IRL)
     - **blur**: the whole frame over a blurred copy of itself (no face)
   - The title bar is added and the audio is levelled to -14 LUFS.
5. **Files written:**
   - `POSTING.md`: the caption and hashtags to paste, why each clip should work, and where it is in the stream
   - `clips.json`
   - `checks/<clip>.jpg`: 3 frames from each clip, for a quick look

## 2. Who picks the moments (`--brain`)

Kinetiq uses the saved provider when one is selected. Explicit `--brain auto` uses the AI CLI running this skill, falling back to an installed CLI. It runs on the user's own subscription.

| You are running in | Use |
|---|---|
| Claude Code | `--brain claude` (calls `claude -p`) |
| Codex (ChatGPT) | `--brain codex` (calls `codex exec`) |
| Antigravity CLI | `--brain agy` (calls `agy -p`) |
| OpenCode | `--brain opencode` (calls `opencode run`) |
| Anything else, or a nested call fails | `--brain agent`: you pick the moments yourself |

Add `--model <name>` to choose a model for that CLI, for example `--model sonnet` on Claude Code to use less of the subscription.

**Agent mode** (`--brain agent`). The command stops with exit code 3 after listening, and prints a list of `part_XXXXXX.prompt.txt` files, each with its `.answer.json` path.

1. Read each prompt file and follow its instructions.
2. Write only the JSON array to the matching answer file. Include the best usable moment even if it scores 10 or less. Use `[]` only when no moment fits.
3. Run the exact same command again. It continues from where it stopped and makes the clips.

If there are many parts, answer them in batches and re-run. Parts that already have answers are skipped.

## 3. Run it

Run long jobs in the background. Tell the user in plain words what is happening: downloading, listening, picking, making clips.

```
kinetiq find --topic "Valorant"                              # biggest Valorant streams today
kinetiq find --topic "GTA 6" --keywords "gta 6,gta vi,gta6"  # better title matching
kinetiq clip URL --topic "GTA 6"                             # one stream, 3 clips
kinetiq clip "C:\Videos\My game.mp4" --topic "Valorant" --clips 2  # local video
kinetiq clip URL URL URL --topic "Fortnite" --clips 4        # several streams, 2 at a time
kinetiq clip --find --topic "GTA 6" --count 7                # find + clip (~21 clips)
kinetiq clip URL --topic "chess" --section "1:00:00-2:30:00" # only part of a long stream
kinetiq clip URL --topic "GTA 6" --new-only                  # live stream: only what's new
```

**Always pass `--topic`.** It steers both the search and the picking.

- **Keywords:** choose `--keywords` with the spellings people really use in titles. For example GTA 6 → `gta 6,gta vi,gta6`, and League of Legends → `league,lol`.
- **Focus:** use `--focus "..."` for extra direction, for example `--focus "clutch 1v5s and rage moments"` or `--focus "tips beginners can use"`.

| flag | what it does |
|---|---|
| `--clips N` | clips per stream (default 3) |
| `--count N` | with `--find`: how many streams |
| `--when hour/today/week/month` | search window (default today) |
| `--search "words"` | exact YouTube search instead of "<topic> stream" |
| `--parallel N` | streams processed at the same time (default 2) |
| `--section A-B` | only that part, `h:mm:ss-h:mm:ss` |
| `--new-only` | continue from where the last run on this stream ended |
| `--cookies chrome` | on YouTube, use the selected browser only if anonymous access is blocked. Also supports Kick and sub-only Twitch VODs |
| `--cookies-file PATH` | use a private temporary copy of a user-supplied Netscape cookies.txt file. YouTube tries anonymous access first |
| `--download-mode auto/full/sections` | automatic choice, one resumable video without the automatic size cap, or only the clip sections |
| `--layout stack/crop/blur` | force one look (default auto) |
| `--cam x,y,w,h` | facecam box as fractions of the frame, if auto framing gets it wrong |
| `--min / --max` | clip length limits in seconds (default 15-59) |
| `--language en` | skip language detection |
| `--fast` | automatically use working hardware encoding with CPU fallback (default) |
| `--cpu` | force CPU video encoding |
| `--repick` | pick moments again; keeps the downloads |
| `--keep-audio` | keep the stream audio afterwards (it's deleted by default) |

Re-running the same command with the exact URL resumes. Finished steps are cached in `~/Kinetiq/.cache/`. Active downloads continue while they make progress. Audio and full video downloads can resume when the server supports it. An interrupted FFmpeg section restarts.

**Language.** By default, the language is detected separately for each 10-minute block and
each clip, so streamers who switch languages are handled.

- **Hinglish** (Hindi mixed with English): add `--language en`. Captions then come out in Roman letters, the way Indian Shorts are usually captioned. Pure Hindi in Devanagari: `--language hi`.
- **Garbled transcript:** if the transcript in a prompt file looks garbled, the scan model is too small for that language. Set `"scan_model": "base"` in settings.json. It's about 2× slower but much more accurate for non-English speech.

## 4. Finding streams

`find` uses no keys and checks two sources:

- **YouTube search:** long videos for "<topic> stream" from the chosen window, sorted by views.
- **The watchlist** (`~/Kinetiq/watchlist.txt`): lines like `twitch:<login>`, `youtube:@handle` or `kick:<name>`, optionally `| <topic>`. Each creator's newest video with a matching title, from the last 48 hours, is used.

Help the user fill the watchlist with the creators they clip for. That's how Twitch and Kick streams get in.

## 5. After the clips are made: check them

Before you report back, look at `checks/*.jpg` for each clip if you can view images. Otherwise, extract a frame with ffmpeg. Confirm:

- the face is visible in the top panel (stack look)
- the title is readable and names the right person
- the captions are inside the frame

If a facecam crop is wrong, re-run with `--cam x,y,w,h` (fractions of the 16:9 frame; e.g. a top-right cam ≈ `0.72,0.0,0.28,0.3`). Tell the user which clips look strongest, using the scores and the `why` lines.

**Never post for the user.** They post. `POSTING.md` has the caption for each clip. Remind them to:

- watch each clip before posting
- only clip creators who allow it (many big streamers run paid clipping programs)
- post fast, since a clip gets most of its views in its first hours

Settings live in `~/Kinetiq/settings.json`, using any key from `scripts/sc/settings.py`, for example `{"cap_active": "00E5FF", "cam_share": 0.45, "clips": 4}`.

## 6. Problems

- **YouTube verification / Kick 403 / sub-only VOD** → start anonymously. If needed, use a local file or offer a browser profile or cookies.txt file for this job only with the user's permission. For YouTube, the profile is read once per video. Never request raw cookies in chat. A bot check is distinct from age verification. Wait before retrying HTTP 429.
- **"weak sound match"** on a clip → it may be ~1 s off. Check that clip, or `--repick`.
- **The picker CLI fails inside another agent's sandbox** (common in Codex) → `--brain agent`.
- **Low scores** → the strongest valid pick always stays. By default, extra clips must score at least 10 and at least 75% of that video's best score. If there are no usable picks, review the unranked clip selected by speech density.
- **Slow listening** → about 1-3 minutes per stream hour, depending on the CPU. Use `--section` for long streams.
- **Disk** → about 0.1 GB per stream hour while working. The audio is deleted after the clips are made.
