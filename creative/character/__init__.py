"""Characters: one consistent 3D character per chat, shown in any pose and moved with an image-to-video model (Jarvis: picture models + MiniMax H3).

This is its own engine, apart from every other one. It has two uses:
  * A SUPPLIER for the other engines. `hand_off(...)` designs the character (or takes the person's own picture of it), makes the poses the film needs and
    hands them over as pictures in the film's record (`record["photos"]`), so the engine that makes the video (Claude motion, an intro story) uses the real
    character instead of drawing a vector stand-in.
  * A STANDALONE film engine (creative/character/engine.py): when the person asks for a character video and no other engine, it writes the film, makes
    every scene as a clip of the character, and composes it with the big word, the narration and the music.

The character lives in the chat folder (<chat>/character/), so every film of that chat shows the same one. Every paid picture and clip is kept on disk and
named after what made it, so a retry, a revision or a restart never pays twice for the same thing.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import contextvars
import shutil
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

log = logging.getLogger(__name__)

VIDEO_TOMAN = 41_758         # one 5 s clip (MiniMax H3 on Jarvis)
IMAGE_TOMAN = 4_343          # one picture (gemini-3-1-flash-image on Jarvis, 2026-12 list)
CLIP_TOMAN = 41_758          # one 5 s MiniMax H3 clip on Jarvis
CLIP_SECONDS = 5             # every clip is 5 s: a scene longer than that is slowed a little and then holds its last frame (a 10 s clip costs double)
POSE_WORKERS = 4             # Jarvis allows 5 videos in flight per key; one slot is left for anything else

WORDS = re.compile(r"کاراکتر|کارکتر|شخصیت[\s‌]*(?:کارتونی|سه[\s‌]*بعدی|انیمیشنی|ثابت)|مسکات|ماسکوت|\bmascot\b|\bcharacter\b", re.I)


def wanted(text: str) -> bool:
    return bool(WORDS.search(text or ""))


# ── the character ───────────────────────────────────────────────────────────

class Pose(BaseModel):
    model_config = ConfigDict(extra="ignore")
    key: str                      # a-z0-9_ (pointing, thinking, cheering)
    prompt: str                   # English: the pose, the expression, the props, the action frozen in one frame
    alt: str = ""                 # Persian: what the picture shows (for the engine that places it)


class Sheet(BaseModel):
    model_config = ConfigDict(extra="ignore")
    name: str = ""
    description: str              # English: body, face, hair, outfit, colours, proportions: enough to draw the same one every time
    style: str = "stylized 3D animated character render, soft studio lighting, smooth materials, high detail"
    background: str = "#9fd8b8"   # one flat colour behind the character (the films are built on it)
    accent: str = "#ffffff"       # the big word's colour
    shadow: str = "#1d3b2c"       # the big word's outline
    poses: list[Pose] = Field(default_factory=list)


DESIGN = """You are the character designer of a Persian studio that makes vertical reels with ONE recurring 3D character (like the fitness and food reels
where the same rendered character appears in every shot in a different pose). From the request write the character sheet as JSON.

- description: English, 60-110 words: species or person type, age range, body proportions, face, hair, outfit with exact colours, one signature detail.
  It must be specific enough that an image model draws the SAME character every time. No real people, no celebrities, no brand logos on clothing unless
  the request is for that brand's own mascot.
- style: English, the render style (default: stylized 3D animated character, soft studio light). Keep it one line.
- background: one flat hex colour that suits the brand/topic; the character stands on it in every shot. accent and shadow: the big word's fill and
  outline colours, readable on that background.
- poses: 6-8 poses the film's topic will need (key, prompt in English: pose + expression + props + the frozen moment of an action; alt in Persian).
  Full body or three-quarter, always on the same flat background, no text in the picture.
If a reference picture of the character is given, describe THAT character exactly (do not invent a new one)."""


def _fingerprint(*parts: str) -> str:
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:12]


def _llm(schema, system: str, user: str, tokens: int = 6000):
    from creative import llm
    from creative import claude_motion as cm
    return cm._retrying(lambda: llm.ask(schema, system, user, route=cm.ROUTE, tokens=tokens, attempts=2), tries=2, waits=(20,))


def folder_of(directory: Path) -> Path:
    """<chat>/character: the same character for every film of the chat (directory is a film folder: <chat>/motion/<id>)."""
    return Path(directory).parent.parent / "character"


def load(folder: Path) -> dict | None:
    path = folder / "character.json"
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text())
        return data if (folder / data.get("reference", "")).is_file() else None
    except (OSError, ValueError):
        return None


def _reference_prompt(sheet: Sheet) -> str:
    return (f"{sheet.style}. One character, full body, standing in a relaxed neutral pose, facing the camera at a slight angle, centred, generous space around, "
            f"on a plain flat {sheet.background} background, soft contact shadow. Character: {sheet.description} No text, no logo, no frame.")


def design(folder: Path, brief: str, *, picture: Path | None = None, note=None, style: str = "") -> dict:
    """The chat's character: kept if it exists, else designed (sheet + reference picture). `picture`: the person's own picture of their character."""
    folder.mkdir(parents=True, exist_ok=True)
    existing = load(folder)
    if existing:
        return existing
    from brain import jarvis_media
    say = note or (lambda *_, **__: None)
    user = f"REQUEST:\n{brief.strip()[:4000]}"
    if style:
        user += "\n\nTHE REFERENCE VIDEO'S LOOK (what the studio saw in its frames; match its render style, framing and mood unless the request says otherwise):\n" + style.strip()[:2500]
    images = None
    frames = folder.parent / "reference" / "frame-table.jpg"           # the reel the person linked («شبیه این»), read frame by frame
    if picture and Path(picture).is_file():
        user += "\n\nA reference picture of the character is attached (image 1): describe exactly this character."
        images = [Path(picture)]
    elif frames.is_file():
        user += ("\n\nImage 1 is a frame-by-frame sheet of the reference video the person linked. If it is made of a character, design one in the SAME "
                 "render style and spirit, changed as the request asks (another gender, age, brand colours…); otherwise take only its look and mood.")
        images = [frames]
    say("character", "طراح کاراکتر دارد شناسنامهٔ کاراکتر را می‌نویسد: ظاهر، لباس، رنگ‌ها و ژست‌هایی که این فیلم لازم دارد")
    sheet = _ask_sheet(user, images)
    if picture and Path(picture).is_file():
        reference = folder / ("reference" + Path(picture).suffix.lower())
        shutil.copy2(picture, reference)
        say("character", "تصویر خود شما مرجع کاراکتر شد؛ همهٔ ژست‌ها از روی همین ساخته می‌شوند", "done")
    else:
        say("character", "دارم تصویر مرجع کاراکتر را می‌سازم (همهٔ صحنه‌ها از روی همین یک تصویر ساخته می‌شوند تا کاراکتر ثابت بماند)")
        made = jarvis_media.generate_image(_reference_prompt(sheet), folder, aspect="9:16")
        reference = folder / ("reference" + made.suffix)
        made.replace(reference)
    data = {"sheet": sheet.model_dump(), "reference": reference.name, "brief": brief[:2000]}
    (folder / "character.json").write_text(json.dumps(data, ensure_ascii=False, indent=1))
    say("character", f"کاراکتر آماده شد: {sheet.name or 'کاراکتر'}", "done", sheet.description, media=[reference])
    return data


def _ask_sheet(user: str, images: list[Path] | None) -> Sheet:
    if images:
        try:
            from brain.llm import chat_vision
            from creative import claude_motion as cm
            raw, _usage = chat_vision(DESIGN, user + "\n\nAnswer with ONE valid JSON object only.", images=[str(p) for p in images],
                                      route=cm.ROUTE, return_json=True, max_tokens=5000, timeout_seconds=300)
            return Sheet.model_validate(raw)
        except Exception:
            log.warning("character sheet from the picture failed; the sheet is written from the request", exc_info=True)
    return _llm(Sheet, DESIGN, user, tokens=5000)


def pose(folder: Path, character: dict, prompt: str) -> Path:
    """The character in a new pose, edited from the reference picture (cached by the pose's words: the same pose is made once)."""
    sheet = Sheet.model_validate(character["sheet"])
    reference = folder / character["reference"]
    target_stem = "pose_" + _fingerprint(character["reference"], sheet.description, prompt)
    found = sorted((folder / "poses").glob(target_stem + ".*"))
    if found:
        return found[0]
    from brain import jarvis_media
    text = (f"The SAME character as the reference picture: keep the face, body proportions, hair, outfit, colours and the {sheet.style} exactly. "
            f"New shot: {prompt}. Plain flat {sheet.background} background, soft contact shadow, vertical 9:16 framing with the whole figure inside the frame. "
            "No text, no logo, no extra characters unless asked.")
    made = jarvis_media.edit_image(reference, text, folder / "poses", aspect="9:16")
    target = made.with_name(target_stem + made.suffix)
    made.replace(target)
    return target


def clip(folder: Path, picture: Path, motion: str, lively: bool = False, says: str | None = None, language: str = "Persian (Farsi)") -> Path:
    """A 5 s clip that starts on `picture` and moves the character (MiniMax H3; one job per picture+motion, resumed after a restart, never paid twice).
    `lively`: the character really ACTS (gestures, head and body turns, expression change, weight shift), the camera nearly still."""
    from brain import jarvis_media
    if lively:
        text = (f"{motion}. The character ACTS it out with clearly visible movement from the first second: expressive face changes, head turns, both arms and hands "
                "gesturing, the body shifting its weight and stepping, like a character animation shot, not a held pose. Stays exactly on model (same face, outfit and "
                "colours), natural weight and follow-through, camera almost still, same flat background, no cuts, no text.")
        # The model always makes a sound track and, told nothing, invents English dialogue: the mouth then moves to words the film never says.
        # A line to say is spoken in the film's own language, lip-synced; otherwise the character does not talk at all (the narration is a voice-over).
        if says:
            text += f" The character speaks ONLY in {language}, lip-synced, saying exactly: «{says.strip()}». No other words, no English."
        else:
            text += " The character does NOT speak: no dialogue, no words, no lip-sync talking; mouth closed or just smiling/reacting; only light ambient sound."
    else:
        text = (f"{motion}. The character stays exactly on model (same face, outfit and colours), smooth natural motion with weight and follow-through, "
                "static camera with a very slow push-in, same flat background, no cuts, no text.")
    # One clip per picture + motion, whatever the wording around it: a changed prompt (fix32 added the speech line) never pays for the same clip twice.
    import hashlib
    index_file = folder / "clips" / "index.json"
    try:
        index = json.loads(index_file.read_text()) if index_file.is_file() else {}
    except (OSError, ValueError):
        index = {}
    key = hashlib.sha256(Path(picture).read_bytes()).hexdigest()[:16] + "|" + motion + "|" + ("lively" if lively else "calm") + "|" + (says or "")
    known = folder / "clips" / index.get(key, "-")
    if known.is_file() and known.stat().st_size > 10_000:
        return known
    made = jarvis_media.image_to_video(picture, text, folder / "clips", seconds=CLIP_SECONDS, aspect="9:16")
    try:
        index = json.loads(index_file.read_text()) if index_file.is_file() else {}
        index[key] = made.name
        index_file.write_text(json.dumps(index, ensure_ascii=False))
    except (OSError, ValueError):
        log.warning("the clip index could not be saved", exc_info=True)
    return made


# ── handing the character to another engine ─────────────────────────────────

def own_picture(record: dict) -> Path | None:
    """The person's own attached picture (their mascot or character), never a product photo read from a linked page."""
    return next((Path(p["file"]) for p in record.get("photos") or [] if "person's own" in str(p.get("alt", "")) and Path(p["file"]).is_file()), None)


def measured_ground(files: list[str]) -> str | None:
    """The flat ground colour the poses were really drawn on: the median of their border pixels, as #rrggbb (None when nothing could be read)."""
    from PIL import Image
    samples: list[tuple[int, int, int]] = []
    for file in files:
        try:
            with Image.open(file) as image:
                rgb = image.convert("RGB").resize((64, 112))
        except Exception:
            continue
        px = rgb.load()
        w, h = rgb.size
        samples += [px[x, y] for x in range(w) for y in (0, 1, h - 1)] + [px[x, y] for y in range(h) for x in (0, 1, w - 2, w - 1)]
    if not samples:
        return None
    median = [sorted(c[i] for c in samples)[len(samples) // 2] for i in range(3)]
    return "#{:02x}{:02x}{:02x}".format(*median)


def hand_off(directory: Path, record: dict, note=None, cancelled=lambda: False, clips: bool = False) -> dict:
    """Before another engine writes its film: the character and its poses go into record["photos"] as the film's real pictures. Returns the record."""
    folder = folder_of(directory)
    say = note or (lambda *_, **__: None)
    own = own_picture(record)
    character = design(folder, record.get("request", ""), picture=own, note=note, style=record.get("style", ""))
    sheet = Sheet.model_validate(character["sheet"])
    poses = sheet.poses[:8]
    say("character-poses", f"دارم {len(poses)} ژست کاراکتر را برای این فیلم می‌سازم")
    made: list[dict] = []

    def one(p: Pose):
        if cancelled():
            return None
        try:
            return {"file": str(pose(folder, character, p.prompt)), "alt": f"the film's 3D character ({sheet.name}): {p.alt or p.prompt}"}
        except Exception as exc:
            log.warning("character pose %s failed: %s", p.key, str(exc)[:200])
            return None

    contexts = [contextvars.copy_context() for _ in poses]       # the chat/user identity rides along, so every picture lands on this chat's bill
    with ThreadPoolExecutor(max_workers=POSE_WORKERS) as pool:
        made = [m for m in pool.map(lambda pair: pair[0].run(one, pair[1]), zip(contexts, poses)) if m]
    moving: list[dict] = []
    if clips and made and not cancelled():
        wanted = [(m, p) for m, p in zip(made, poses)][:6]
        say("character-clips", f"دارم برای {len(wanted)} ژست یک کلیپ متحرک ۵ ثانیه‌ای می‌سازم تا کاراکتر واقعاً حرکت کند "
            "(کلیپ‌های قبلاً ساخته‌شده دوباره ساخته نمی‌شوند)")

        def move(pair):
            m, p = pair
            try:
                return {"file": str(clip(folder, Path(m["file"]), p.prompt, lively=True)), "alt": f"the film's 3D character ({sheet.name}) MOVING clip of: {p.alt or p.prompt}"}
            except Exception as exc:
                log.warning("character clip %s failed: %s", p.key, str(exc)[:200])
                return None
        cc = [contextvars.copy_context() for _ in wanted]
        with ThreadPoolExecutor(max_workers=POSE_WORKERS) as pool:
            moving = [m for m in pool.map(lambda pair: pair[0].run(move, pair[1]), zip(cc, wanted)) if m]
        say("character-clips", f"{len(moving)} کلیپ متحرک از {len(wanted)} آماده شد", "done", media=[m["file"] for m in moving])
    reference = {"file": str(folder / character["reference"]), "alt": f"the film's 3D character ({sheet.name}), reference pose"}
    say("character-poses", f"{len(made)} ژست از {len(poses)} آماده شد و به موتور سازندهٔ فیلم داده شد", "done",
        media=[reference["file"]] + [m["file"] for m in made])
    others = [p for p in record.get("photos") or [] if str(p.get("file")) != str(own) and not str(p.get("file", "")).startswith(str(folder))]   # a revision does not add the poses twice
    # The poses and clips are all shot on ONE flat ground colour. The colour the picture model really drew (measured, not the asked hex) becomes the
    # film's backdrop, so the character stands IN the scene with no frame and no seam (the owner, 2026-12-18: «رنگ پس زمینه رو کارگردان بده»).
    ground = measured_ground([reference["file"]] + [m["file"] for m in made]) or sheet.background
    reference["alt"] += f"; the flat ground colour of every character picture and clip is {ground}"
    record["photos"] = ([{**p, "ground": ground} for p in [reference] + made + moving] + others)[:24]     # staging moves each one's ground onto this colour
    record["character"] = {"folder": str(folder), "name": sheet.name, "ground": ground}
    return record
