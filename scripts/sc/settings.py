"""Every knob in one place. Override any of them in ~/Kinetiq/settings.json."""

from .common import DATA, Problem, read_json

DEFAULTS = {
    # finding streams
    "search_suffix": "stream",       # YouTube search = "<topic> <suffix>"; "" for any long video
    "search_when": "today",          # hour | today | week | month
    "max_age_hours": 48,             # watchlist videos older than this are skipped

    # listening
    "scan_model": "tiny",            # Whisper model for the whole stream (fast)
    "caption_model": "base",         # Whisper model for each clip's captions (accurate)
    "language": None,                # None = detect once per stream, or e.g. "en", "hi", "es"
    "block_minutes": 10,             # audio is processed and cached in blocks of this size
    "volume_jump_db": 7.0,           # this much louder than the surrounding minutes = a spike
    "chat_jump": 3.0,                # chat this many times its usual speed = a spike
    "chat_replay": True,             # read YouTube live-chat replays when there is one
    "chat_timeout": 360,

    # picking
    "clips": 3,                      # clips per stream
    "min_len": 15,
    "max_len": 59,                   # stays under the 60 s Shorts limit
    "part_minutes": 10,              # transcript window sent to the AI per call
    "part_overlap": 20,              # seconds shared by neighbouring windows
    "picks_per_part": 3,
    "brain_parallel": 3,             # AI calls at the same time
    "min_score": "auto",             # per video, or a numeric cutoff for additional clips

    # framing
    "width": 1080,
    "height": 1920,
    "layout": "auto",                # auto | stack | crop | blur
    "cam_share": 0.40,               # stack layout: share of the height given to the facecam
    "big_face": 0.13,                # face wider than this share of the frame = talking head

    # title bar
    "title_font_file": None,         # None = a bold system font
    "title_size": 56,
    "title_bg": "FFFFFF",
    "title_fg": "111111",
    "title_top": 0.07,               # used when there is no facecam seam to sit on

    # captions
    "hinglish": True,                # Roman Hindi and English for Hindi speech
    "cap_font": "Arial Black",
    "cap_size": 86,
    "cap_words": 3,
    "cap_color": "FFFFFF",
    "cap_active": "FFD400",
    "cap_outline": 7,
    "cap_upper": True,
    "cap_y": 0.70,                   # vertical position of the caption line (0 top, 1 bottom)

    # output
    "video_height": 1080,            # prefer 1080p, then 720p
    "download_mode": "auto",         # auto | sections | full
    "crf": 21,
    "x264_preset": "fast",
    "loudness": -14,                 # LUFS; None to leave the audio as it is
    "audio_kbps": 192,
}


def load(cli=None):
    cfg = dict(DEFAULTS)
    user = DATA / "settings.json"
    if user.exists():
        data = read_json(user)
        if not isinstance(data, dict):
            raise Problem(f"{user} is not valid JSON")
        unknown = set(data) - set(DEFAULTS)
        if unknown:
            raise Problem(f"{user}: unknown setting(s) {', '.join(sorted(unknown))}")
        cfg.update(data)
    for key, value in (cli or {}).items():
        if value is not None:
            cfg[key] = value
    height = cfg["video_height"]
    if height is not None and (type(height) is not int or height < 720):
        raise Problem("video_height must be 1080 or 720.")
    # Keep old settings files usable without ever opting back in to 4K.
    cfg["video_height"] = 1080 if height is None or height >= 1080 else 720
    if cfg["download_mode"] not in ("auto", "sections", "full"):
        raise Problem("download_mode must be auto, sections or full.")
    score = cfg["min_score"]
    if score != "auto" and (type(score) not in (int, float) or not 0 <= score <= 100):
        raise Problem('min_score must be "auto" or a number between 0 and 100.')
    return cfg
