"""One film, its own colour. The engines used to wear one fixed accent (gold-brown, coral, orange) on every video; this chooses it per video, from the video's own
colours, the topic's feeling and what the person asked, and builds each engine's palette around it. Pure helpers + one small model call with a deterministic fallback."""
from __future__ import annotations

import colorsys
import hashlib
import logging
import os
import re
import subprocess
from pathlib import Path

log = logging.getLogger(__name__)
HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


def clean_hex(value: object) -> str:
    text = str(value or "").strip()
    return text.upper() if HEX.match(text) else ""


def _hls(accent: str) -> tuple[float, float, float]:
    r, g, b = (int(accent[i:i + 2], 16) / 255 for i in (1, 3, 5))
    return colorsys.rgb_to_hls(r, g, b)


def hexof(hue: float, light: float, sat: float) -> str:
    x = colorsys.hls_to_rgb(hue % 1.0, max(0.0, min(1.0, light)), max(0.0, min(1.0, sat)))
    return "#" + "".join(f"{round(v * 255):02X}" for v in x)


def rgbof(hue: float, light: float, sat: float) -> str:
    x = colorsys.hls_to_rgb(hue % 1.0, max(0.0, min(1.0, light)), max(0.0, min(1.0, sat)))
    return ",".join(str(round(v * 255)) for v in x)


def _lum(color: str) -> float:
    def chan(v: int) -> float:
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = (int(color[i:i + 2], 16) for i in (1, 3, 5))
    return 0.2126 * chan(r) + 0.7152 * chan(g) + 0.0722 * chan(b)


def contrast(a: str, b: str) -> float:
    la, lb = sorted((_lum(a), _lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def footage_colors(video: Path, count: int = 4) -> list[str]:
    """The video's own dominant colours (hex, most common first), from five frames: the accent is chosen against them, not out of habit."""
    from PIL import Image
    import tempfile
    try:
        duration = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(video)],
                                        capture_output=True, text=True, timeout=30).stdout.strip() or 0)
    except Exception:
        duration = 0.0
    pixels: list[tuple[int, int, int]] = []
    try:
        with tempfile.TemporaryDirectory() as tmp:
            for n in range(5):
                at = duration * (0.1 + 0.2 * n) if duration else n
                frame = Path(tmp) / f"c{n}.png"
                subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{at:.2f}", "-i", str(video), "-vf", "scale=64:-2", "-frames:v", "1", str(frame)],
                               capture_output=True, timeout=60)
                if frame.is_file():
                    with Image.open(frame) as image:
                        pixels.extend(image.convert("RGB").getdata())
        if not pixels:
            return []
        sheet = Image.new("RGB", (len(pixels), 1))
        sheet.putdata(pixels)
        quant = sheet.quantize(colors=count + 2, method=Image.Quantize.MEDIANCUT)
        palette = quant.getpalette() or []
        out = []
        for _, index in sorted(quant.getcolors() or [], reverse=True)[:count]:
            r, g, b = palette[index * 3: index * 3 + 3]
            out.append(f"#{r:02X}{g:02X}{b:02X}")
        return out
    except Exception:
        log.debug("footage colours not read", exc_info=True)
        return []


def fallback_accent(colors: list[str], seed: str) -> str:
    """No model answer: the accent opposite the footage's most colourful hue (a warm room gets a cool accent and the other way round); a grey frame takes a hue from the seed."""
    best = None
    for c in colors:
        h, l, s = _hls(c)
        if s > 0.18 and 0.12 < l < 0.9 and (best is None or s > best[1]):
            best = (h, s)
    if best:
        return hexof(best[0] + 0.5, 0.52, 0.78)
    hues = (0.55, 0.0, 0.08, 0.33, 0.75, 0.48)
    return hexof(hues[int(hashlib.sha256(seed.encode()).hexdigest(), 16) % len(hues)], 0.52, 0.78)


def choose_accent(text: str, colors: list[str], request: str, seed: str) -> tuple[str, str]:
    """(accent #RRGGBB, one-line reason) for a film: a colour the person asked for wins; else the model picks from the footage's colours and the topic's feeling."""
    try:
        from pydantic import BaseModel, ConfigDict
        from creative import llm

        class _Pick(BaseModel):
            model_config = ConfigDict(extra="ignore")
            accent: str = ""
            reason: str = ""

        system = ("You choose the ONE accent colour of a short vertical Persian talking-head film (its graphics, icons, highlights). Never default to gold/orange/coral out of habit. "
                  "Priority: (1) a colour or brand colour the person's notes ask for; (2) a colour that stands out against the footage's own colours yet belongs with them "
                  "(deep teal or electric blue on a warm beige wall, warm amber or coral on a cold grey one, violet on green...); (3) the topic's feeling (money/trust, health, "
                  "energy, calm, urgency, luxury). It must read on both dark glass and a light paper: a saturated mid tone (not pastel, not near-black, not near-white). "
                  'Return strict JSON {"accent": "#RRGGBB", "reason": "one short Persian line"}.')
        user = (f"FOOTAGE COLOURS (most common first): {', '.join(colors) or 'unknown'}\n\nPERSON'S NOTES:\n{(request or '').strip()[:1200] or '-'}\n\nWHAT IS SAID (start):\n{text.strip()[:1500]}")
        pick = llm.ask(_Pick, system, user, route=os.environ.get("CLAUDE_MOTION_ROUTE", "motion_graphic_planner"), tokens=600, attempts=2)
        accent = clean_hex(pick.accent)
        if accent:
            return accent, pick.reason.strip()[:160]
    except Exception as exc:
        log.warning("accent colour model call failed: %s", str(exc)[:200])
    return fallback_accent(colors, seed), ""


def custom_palette(accent: str, base: str = "") -> dict:
    """The premium kit's palette entry built around ONE accent (same keys as the named palettes in claude_premium/kit/src/tokens.tsx)."""
    h, l, s = _hls(accent)
    if l < 0.2 or s < 0.08:
        # «black» (and white/grey: a colourless accent must never be pushed to a saturated hue, white used to turn the film red)
        # «black»: a near-black accent cannot be drawn on a dark film, so the film turns black and white: white and silver marks, graphics and captions on black glass
        return {"cream": "#FFFFFF", "gold": "#DADADA",
                "goldGrad": "linear-gradient(180deg, #FFFFFF 0%, #E4E4E4 45%, #A9A9A9 100%)",
                "darkGrad": "linear-gradient(180deg, #2B2B2B 0%, #141414 55%, #050505 100%)",
                "ink": "#0B0B0B", "glow": "255,255,255", "leak1": "120,120,120", "leak2": "200,200,200", "vig": "0,0,0",
                "glass": ["rgba(18,18,18,0.62)", "rgba(6,6,6,0.5)"], "glassBorder": "rgba(255,255,255,0.22)",
                "pill": "rgba(0,0,0,0.5)", "rule": "rgba(255,255,255,0.32)"}
    s = max(0.45, min(0.95, s))
    mid = max(0.52, min(0.7, l))
    return {"cream": hexof(h, 0.94, 0.35), "gold": hexof(h, mid, s),
            "goldGrad": f"linear-gradient(180deg, {hexof(h, 0.93, s * 0.6)} 0%, {hexof(h, mid + 0.1, s)} 45%, {hexof(h, mid - 0.14, s)} 100%)",
            "darkGrad": f"linear-gradient(180deg, {hexof(h, 0.22, 0.45)} 0%, {hexof(h, 0.11, 0.5)} 55%, {hexof(h, 0.04, 0.5)} 100%)",
            "ink": hexof(h, 0.1, 0.5), "glow": rgbof(h, 0.92, 0.7), "leak1": rgbof(h, 0.6, 0.95), "leak2": rgbof(h, 0.75, 0.9), "vig": rgbof(h, 0.04, 0.6),
            "glass": [f"rgba({rgbof(h, 0.12, 0.35)},0.55)", f"rgba({rgbof(h, 0.05, 0.35)},0.45)"], "glassBorder": f"rgba({rgbof(h, 0.88, 0.7)},0.28)",
            "pill": f"rgba({rgbof(h, 0.05, 0.4)},0.42)", "rule": f"rgba({rgbof(h, 0.88, 0.7)},0.35)"}


def kit_theme(accent: str) -> dict:
    """The Claude talking kit's colours (CORAL & co. in claude_talking/kit/src/ui.tsx) and its light backgrounds, tinted with the accent. White text on `main` must stay readable."""
    h, l, s = _hls(accent)
    neutral = s < 0.08                                          # black / white / grey stays colourless, never turned into a red
    s = 0.0 if neutral else max(0.5, min(0.9, s))
    main = hexof(h, 0.22 if neutral else 0.56, s)
    for light in (0.52, 0.48, 0.44, 0.4, 0.36):               # the big white-on-accent labels keep a readable contrast
        if contrast(main, "#FFFFFF") >= 3.2:
            break
        main = hexof(h, light, s)
    ml = _hls(main)[1]
    return {"main": main, "light": hexof(h, 0.78, min(0.85, s)), "top": hexof(h, ml + 0.1, s), "bottom": hexof(h, ml - 0.13, s),
            "paper": hexof(h, 0.95, 0.22), "paperGraphic": hexof(h, 0.94, 0.2), "paperAlt": hexof(h, 0.89, 0.28), "paperEnd": hexof(h, 0.9, 0.18)}


def pack_palette(base, accent: str):
    """A style pack's Palette re-coloured around `accent` (panel paper tinted, a complementary second accent), keeping the pack's own structure and its legibility."""
    h, l, s = _hls(accent)
    neutral = s < 0.08
    s = 0.0 if neutral else max(0.5, min(0.9, s))
    main = hexof(h, 0.22 if neutral else 0.52, s)
    for light in (0.48, 0.44, 0.4, 0.36, 0.32):
        if contrast(main, "#FFFFFF") >= 3.2:
            break
        main = hexof(h, light, s)
    data = base.model_dump()
    dark_panel = _lum(data["panel_bg"]) < 0.2
    data.update(accent=main, accent_2=hexof(h + 0.5, 0.4, 0.5), dark=hexof(h, 0.05, 0.3))
    if not dark_panel:
        data.update(panel_bg=hexof(h, 0.92, 0.3), panel_ink=hexof(h, 0.08, 0.3))
    else:
        data.update(panel_bg=hexof(h, 0.06, 0.3), card=hexof(h, 0.13, 0.25))
    if abs(((h - 0.13 + 0.5) % 1.0) - 0.5) < 0.07:             # an accent near the word highlight's yellow: the highlight moves to white so the two never merge
        data["highlight"] = "#FFFFFF"
    return type(base).model_validate(data)


# ── colour in words: what the person reads and what they can say ─────────────

def color_name(color: str) -> str:
    """A hex colour in plain Persian («آبی»، «نارنجی تیره»، «طلایی»), for what the chat and the Edit tab show instead of «#F5B800»."""
    color = clean_hex(color)
    if not color:
        return "نامشخص"
    h, l, s = _hls(color)
    if s < 0.12:
        return "سفید" if l > 0.85 else "مشکی" if l < 0.15 else "خاکستری"
    deg = h * 360
    if deg < 20 or deg >= 345:
        base = "مرجانی" if (0.5 < l < 0.74 and deg < 20 and s < 0.85) else "قرمز"
    elif deg < 35:
        base = "قهوه‌ای" if l < 0.4 else "نارنجی"
    elif deg < 52:
        base = "قهوه‌ای" if l < 0.3 else "طلایی"
    elif deg < 70:
        base = "زرد"
    elif deg < 150:
        base = "سبز"
    elif deg < 190:
        base = "فیروزه‌ای"
    elif deg < 250:
        base = "آبی"
    elif deg < 290:
        base = "بنفش"
    else:
        base = "صورتی"
    if base in ("قهوه‌ای",):
        return base
    return base + (" روشن" if l > 0.72 else " تیره" if l < 0.3 else "")


_WORD_COLORS = (("آبی آسمانی", "#4DA3FF"), ("آبی کاربنی", "#1B3A6B"), ("سرمه‌ای", "#1B3A6B"), ("فیروزه‌ای", "#1FA3A3"), ("فیروزه ای", "#1FA3A3"), ("نارنجی", "#F57C00"),
                ("طلایی", "#F5B800"), ("زرد", "#FFD23F"), ("سبز", "#2E9E5B"), ("قرمز", "#E53935"), ("سرخابی", "#D81B60"), ("صورتی", "#E8559A"), ("بنفش", "#7C4DFF"),
                ("آبی", "#2F6FED"), ("مشکی", "#111111"), ("سفید", "#FFFFFF"), ("قهوه‌ای", "#8B5A2B"), ("قهوه ای", "#8B5A2B"),
                ("turquoise", "#1FA3A3"), ("orange", "#F57C00"), ("gold", "#F5B800"), ("yellow", "#FFD23F"), ("green", "#2E9E5B"), ("red", "#E53935"), ("pink", "#E8559A"),
                ("purple", "#7C4DFF"), ("blue", "#2F6FED"), ("white", "#FFFFFF"), ("black", "#111111"))


def parse_color_request(text: str) -> str:
    """The colour a short message asks the film to have («رنگ رو آبی کن»، «#1FA3A3»، «make it purple»), or "" when the message is not just about colour. Deliberately strict:
    a longer instruction that mentions a colour is left to the normal edit path."""
    text = " ".join(str(text or "").split())
    if not text or len(text) > 70:
        return ""
    hexed = re.search(r"#[0-9a-fA-F]{6}\b", text)
    lowered = text.lower()
    wants = re.search(r"(رنگ|color|colour|accent|make it|set it)", lowered) or re.search(r"(کن|بزن|بذار|بگذار|باشه|بشه|بده|بشود|باشد)\s*[.!؟?]*$", text)
    if not wants:
        return ""
    if hexed:
        return hexed.group(0).upper()
    found = [(lowered.find(w.lower()), hexv) for w, hexv in _WORD_COLORS if w.lower() in lowered]
    if not found:
        return ""
    # the longest-named colour that matched first in the sentence wins («آبی آسمانی» before «آبی»)
    for word, hexv in _WORD_COLORS:
        if word.lower() in lowered:
            return hexv
    return ""

