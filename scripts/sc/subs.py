"""Word-by-word captions as an ASS subtitle file (burned in by ffmpeg/libass).

Words are shown a few at a time; the word being spoken is coloured and slightly larger.
A phrase stays on screen through short breaths so captions never flicker."""

import re
import unicodedata

# Whisper sometimes mixes scripts within one line despite the Roman Hindi prompt.
_COMMON = {
    "मैं": "main", "में": "mein", "है": "hai", "हैं": "hain", "हूँ": "hoon",
    "ये": "yeh", "यह": "yeh", "वह": "woh", "वो": "woh", "और": "aur",
    "नहीं": "nahi", "नही": "nahi", "क्या": "kya", "क्यों": "kyun", "कोई": "koi",
    "अरे": "arre", "भाई": "bhai", "रहा": "raha", "रही": "rahi", "रहे": "rahe",
    "बहुत": "bahut", "अच्छा": "achha", "मुझे": "mujhe", "था": "tha", "थी": "thi",
    "तो": "toh", "ही": "hi", "भी": "bhi", "की": "ki", "का": "ka", "हुआ": "hua",
    "आप": "aap", "अब": "ab", "अभी": "abhi", "यहाँ": "yahan", "यहां": "yahan",
    "पता": "pata", "गया": "gaya", "गई": "gayi", "लिया": "liya", "देख": "dekh",
    "कर": "kar", "करना": "karna", "करते": "karte", "करता": "karta", "करती": "karti",
    "करो": "karo", "इसको": "isko", "उसको": "usko", "उसने": "usne", "कैसे": "kaise",
    "होगा": "hoga", "लगता": "lagta", "कहा": "kaha", "वाला": "wala", "चाहिए": "chahiye",
}
_CONSONANTS = dict(zip("कखगघङचछजझञटठडढणतथदधनपफबभमयरलवशषसह",
                       "k kh g gh ng ch chh j jh ny t th d dh n t th d dh n p ph b bh m y r l v sh sh s h".split()))
_VOWELS = dict(zip("अआइईउऊऋएऐओऔािीुूृेैोौंँःॉ",
                   "a aa i ee u oo ri e ai o au aa i ee u oo ri e ai o au n n h o".split()))


def _roman_word(match):
    word = match.group()
    if word in _COMMON:
        return _COMMON[word]
    pieces = []
    for i, ch in enumerate(word):
        if ch in _CONSONANTS:
            pieces.append(_CONSONANTS[ch])
            if i + 1 < len(word) and word[i + 1] in _CONSONANTS:
                pieces.append("a")
        elif ch in _VOWELS:
            pieces.append(_VOWELS[ch])
        elif ch.isdecimal():
            pieces.append(str(int(ch)))
    return "".join(pieces).replace("aaee", "ai").replace("aae", "aye")


def roman_hindi(text):
    """Preserve Latin words and romanize Hindi tokens without translating the line."""
    text = unicodedata.normalize("NFKD", text).replace("।", ".").replace("॥", ".")
    text = re.sub(r"[\u0900-\u097f]+", _roman_word, text)
    return text.encode("ascii", "ignore").decode().strip()

STYLE = """[Script Info]
ScriptType: v4.00+
PlayResX: {w}
PlayResY: {h}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, \
Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, \
Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Word,{font},{size},{fill},{fill},&H00000000,&H80000000,-1,0,0,0,100,100,1,0,1,\
{outline},2,5,60,60,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

BREATH = 0.25     # release the caption during a pause


def _colour(hex6):
    h = hex6.lstrip("#")
    return f"&H00{h[4:6]}{h[2:4]}{h[0:2]}".upper()


def _t(sec):
    sec = max(0.0, sec)
    cs = int(round(sec * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def _clean(word):
    return word.replace("{", "").replace("}", "").replace("\\", "").strip()


def clean_timings(words, length):
    """Drop collapsed timestamps and keep each highlight inside the audible interval."""
    out = []
    for w in words:
        start = round(max(0.0, w["s"]), 2)
        end = round(min(w["e"], length, start + 1.25), 2)
        if end <= start or not _clean(w["w"]):
            continue
        if out and start <= out[-1]["s"]:
            continue
        if out:
            out[-1]["e"] = min(out[-1]["e"], start)
        out.append(dict(w, s=start, e=end))
    return out


def phrases(words, size, max_chars=18):
    out, cur = [], []
    for i, w in enumerate(words):
        if cur and (w.get("break") or sum(len(t["w"]) + 1 for t in cur) + len(w["w"]) > max_chars):
            out.append(cur)
            cur = []
        cur.append(w)
        nxt = words[i + 1]["s"] - w["e"] if i + 1 < len(words) else 9
        punct = w["w"].endswith((".", "!", "?")) or (w["w"].endswith(",") and len(cur) >= 2)
        if len(cur) >= size or nxt > BREATH or (punct and (len(cur) >= 2 or nxt > 0.25)):
            out.append(cur)
            cur = []
    if cur:
        out.append(cur)
    return out


def write(words, length, path, cfg):
    """`words` are in clip time (0 = first frame). Writes `path`, returns it."""
    fill, active = _colour(cfg["cap_color"]), _colour(cfg["cap_active"])
    x, y = cfg["width"] // 2, int(cfg["height"] * cfg["cap_y"])
    rows = [STYLE.format(w=cfg["width"], h=cfg["height"], font=cfg["cap_font"],
                         size=cfg["cap_size"], fill=fill, outline=cfg["cap_outline"])]
    words = clean_timings(words, length)
    groups = phrases(words, cfg["cap_words"], max(8, int(cfg["width"] / (cfg["cap_size"] * 0.74))))
    for gi, group in enumerate(groups):
        texts = [_clean(w["w"]) for w in group]
        if cfg["cap_upper"]:
            texts = [t.upper() for t in texts]
        hard_stop = groups[gi + 1][0]["s"] if gi + 1 < len(groups) else length
        for wi, w in enumerate(group):
            start = max(0.0, w["s"])
            next_start = group[wi + 1]["s"] if wi + 1 < len(group) else hard_stop
            end = min(next_start, w["e"] + 0.12, length)
            if _t(end) == _t(start):
                continue
            parts = []
            for j, text in enumerate(texts):
                if j == wi:
                    parts.append(f"{{\\c{active}&\\fscx110\\fscy110}}{text}{{\\c{fill}&\\fscx100\\fscy100}}")
                else:
                    parts.append(text)
            rows.append(f"Dialogue: 0,{_t(start)},{_t(end)},Word,,0,0,0,,"
                        f"{{\\pos({x},{y})}}" + " ".join(parts))
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")
    return path
