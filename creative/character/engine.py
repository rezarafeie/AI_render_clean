"""The standalone character film: a vertical reel where every scene is the chat's 3D character in a new pose, moving, with a big Persian word on its cue.

Stages (each leaves a file a person can check; a stopped or failed run continues from what it already made, nothing paid is made twice):
1. character   the chat's character (creative/character): kept if the chat has one, else designed + one reference picture
2. script      the film: 6-10 short lines, for each line the big word, its cue word, the pose and the motion            → character_film.json
3. voice       the lines read in one take (the studio's narration), cut per line with word times                       → voice/*.wav, timing.json
4. scenes      per line: a pose edited from the reference, then a 5 s clip of it (MiniMax H3); a clip that cannot be made
               becomes the pose picture with a slow push (the film never waits on one scene)                           → character/poses, character/clips
5. compose     a fixed Remotion template (kit/src/Video.tsx): clip + big word + lit caption; scene stills for the chat  → work/
6. render      the cloud renderer (server when the cloud is off), then the music bed under the voice                  → work/motion.mp4
"""
from __future__ import annotations

import contextvars
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from creative import character as ch

log = logging.getLogger(__name__)

HERE = Path(__file__).resolve().parent
KIT = HERE / "kit"
FPS, W, H = 30, 1080, 1920
LEAD, GAP, TAIL = 0.3, 0.25, 1.6
MAX_SCENES = 10


class Scene(BaseModel):
    model_config = ConfigDict(extra="ignore")
    line: str                     # the narration sentence (Persian, as spoken; short: one clip is 5 s)
    word: str = ""                # the big word on screen (1-3 Persian words): the line's punch
    moment: str = ""              # the spoken word of the line on which the big word pops
    pose: str = ""                # English: the character's pose, expression and props in this scene (one frozen frame)
    motion: str = ""              # English: what the character does over 5 s, one continuous action
    place: str = "top"            # top | bottom: where the big word sits (away from the character's face)


class Film(BaseModel):
    model_config = ConfigDict(extra="ignore")
    questions: list[str] = Field(default_factory=list)
    title: str = ""
    summary: str = ""
    scenes: list[Scene] = Field(default_factory=list)


SCRIPT = """You write and direct a Persian vertical reel (Instagram, 30-50 seconds) whose ONLY visual is one recurring 3D character (described below) acting
out every line, like the fitness/food reels where the same rendered character appears in each shot in a new pose with one huge word on screen.

Write 6-10 scenes. For each:
- line: one spoken Persian sentence, natural and conversational, 6-13 words (it must fit in about 4-5 seconds). The first line is a hook. The last line is a
  clear takeaway or call to action. Numbers in words. No English unless it is a brand name.
- word: the one to three Persian words that land the line (shown huge on screen). It must be IN the line or its exact meaning.
- moment: the word of the line (copied exactly as written in the line) on which the big word should pop.
- pose: English, the character's pose + expression + props for this line, one frozen frame that SHOWS the idea (pushing a burger away, standing on a
  scale scratching the head, lifting a barbell). Different from the previous scene.
- motion: English, what the character does over 5 seconds starting from that pose: one continuous, readable action (no scene change, no camera cut).
- place: top or bottom: where the big word goes so it does not cover the character's face (top for most; bottom when the pose is high in frame).
If the request is too vague to make a film, return only questions (Persian) and no scenes."""


def _llm(schema, system: str, user: str, tokens: int = 6000):
    from creative import llm
    from creative import claude_motion as cm
    return cm._retrying(lambda: llm.ask(schema, system, user, route=cm.ROUTE, tokens=tokens, attempts=2), tries=2, waits=(20,))


def write_film(request: str, sheet: ch.Sheet, *, context: str = "", style: str = "", answers: list[str] | None = None, previous: Film | None = None,
               change: str = "") -> Film:
    parts = [f"REQUEST:\n{request.strip()[:4000]}", f"THE CHARACTER ({sheet.name}):\n{sheet.description}"]
    if style:
        parts.append("THE REFERENCE VIDEO'S STYLE (follow its rhythm, its kind of shots and its big-word treatment):\n" + style.strip()[:2500])
    if context:
        parts.append("FACTS the person gave:\n" + context.strip()[:5000])
    if answers:
        parts.append("ANSWERS OF THE PERSON:\n" + "\n".join(answers))
    if previous and change:
        parts.append("THE FILM AS IT IS (JSON):\n" + previous.model_dump_json() + "\n\nTHE PERSON ASKS FOR THIS CHANGE: " + change.strip()[:1500]
                     + "\nKeep every scene the change does not touch EXACTLY as it is (same line, pose and motion), so its clip is reused.")
    film = _llm(Film, SCRIPT, "\n\n".join(parts), tokens=6000)
    film.scenes = [s for s in film.scenes if s.line.strip()][:MAX_SCENES]
    for s in film.scenes:
        s.place = "bottom" if s.place == "bottom" else "top"
    return film


# ── voice ───────────────────────────────────────────────────────────────────

_STRIP = re.compile(r"[\.،,!؟?:…«»\"'()\[\]]+")


def _words(chars: str, starts: list[float], dur: float) -> list[dict]:
    words = []
    for m in re.finditer(r"\S+", chars):
        clean = _STRIP.sub("", m.group(0))
        if not clean or re.fullmatch(r"\[[a-z ]+\]", m.group(0)):
            continue
        words.append({"t": clean, "s": round(starts[min(m.start(), len(starts) - 1)] if starts else 0.0, 3)})
    for i, w in enumerate(words):
        w["e"] = words[i + 1]["s"] if i + 1 < len(words) else round(dur, 3)
    return words


def voice(film: Film, folder: Path, record: dict, hooks) -> dict:
    """The lines in one take (the studio's narration), one clip per line with word times → the film's timeline."""
    from brain import localize
    from creative import claude_motion as cm
    from creative.audio import narrate, persian, pronounce
    texts = [persian.speakable(s.line, record.get("pronunciations") or {}).strip() for s in film.scenes]
    texts = pronounce.prepare(texts, route=cm.ROUTE)
    speaker, model = localize._cast(" ".join(texts), record.get("voice_id", ""))
    clips = narrate.narrate(texts, speaker, model, folder, tempo=narrate.TEMPO,
                            on_line=lambda n, total: hooks.note("voice", f"نریشن جمله {n} از {total} آماده شد"))
    scenes, audio, cursor = [], [], LEAD
    for i, item in enumerate(clips, 1):
        scenes.append({"id": f"{i:02d}", "text": item["text"], "start": round(cursor, 3), "dur": round(item["dur"], 3),
                       "words": _words(item["text"], item.get("starts") or [], item["dur"])})
        audio.append({"path": item["path"], "start": round(cursor, 3), "duration": round(item["dur"], 3)})
        cursor += item["dur"] + GAP
    total = round(cursor - GAP + TAIL, 3)
    for i, s in enumerate(scenes):
        s["end"] = scenes[i + 1]["start"] if i + 1 < len(scenes) else total
    return {"fps": FPS, "width": W, "height": H, "total": total, "scenes": scenes, "audio": audio}


def _norm(text: str) -> str:
    return re.sub(r"[ً-ْـ‌‍]", "", text).replace("ي", "ی").replace("ك", "ک")


def cue(scene: dict, moment: str) -> float:
    """When the big word pops: the start of the spoken `moment` word (else 0.45 s in)."""
    target = _norm(_STRIP.sub("", moment or "")).split()
    if target:
        for w in scene["words"]:
            if _norm(w["t"]).startswith(target[0]) or target[0].startswith(_norm(w["t"])) and len(_norm(w["t"])) > 2:
                return round(max(0.15, w["s"]), 3)
    return 0.45


# ── scenes ──────────────────────────────────────────────────────────────────

def _last_frame(video: Path) -> Path:
    still = video.with_suffix(".last.jpg")
    if not still.is_file():
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-sseof", "-0.15", "-i", str(video), "-frames:v", "1", "-q:v", "3", str(still)], check=True)
    return still


def make_scenes(folder: Path, character: dict, film: Film, hooks, *, clips: bool = True) -> list[dict]:
    """Per scene: the pose (edited from the reference), then its clip. A failed clip falls back to the pose; a failed pose to the reference picture."""
    out: list[dict | None] = [None] * len(film.scenes)
    # what each scene already got (its picture and clip), by scene number: a resumed run whose texts were polished again still finds them
    made_path = folder / "scenes_made.json"
    try:
        made = {int(k): v for k, v in json.loads(made_path.read_text(encoding="utf-8")).items()}
    except (OSError, ValueError, AttributeError):
        made = {}
    lock = __import__("threading").Lock()

    def remember(index: int, key: str, path) -> None:
        with lock:
            made.setdefault(index, {})[key] = str(Path(path).relative_to(folder)) if Path(path).is_relative_to(folder) else str(path)
            try:
                made_path.write_text(json.dumps({str(k): v for k, v in made.items()}, ensure_ascii=False), encoding="utf-8")
            except OSError:
                pass

    def kept(index: int, key: str) -> Path | None:
        value = (made.get(index) or {}).get(key)
        path = (folder / value) if value else None
        return path if path and path.is_file() else None

    def one(index: int) -> None:
        scene = film.scenes[index]
        if hooks.cancelled():
            return
        try:
            picture = kept(index, "picture") or ch.pose(folder, character, scene.pose or scene.line)
            remember(index, "picture", picture)
            hooks.note(f"scene-{index + 1}", f"ژست صحنهٔ {index + 1} آماده شد", "active", media=[picture])
        except Exception as exc:
            log.warning("character scene %d pose failed: %s", index + 1, str(exc)[:200])
            hooks.note(f"scene-{index + 1}", f"ژست صحنهٔ {index + 1} ساخته نشد؛ تصویر مرجع کاراکتر جایش می‌آید", "done", str(exc)[:300])
            picture = folder / character["reference"]
        row = {"picture": str(picture), "clip": None}
        if clips and not hooks.cancelled():
            try:
                row["clip"] = str(kept(index, "clip") or ch.clip(folder, picture, scene.motion or scene.pose or scene.line))
                remember(index, "clip", row["clip"])
                hooks.note(f"scene-{index + 1}", f"کلیپ صحنهٔ {index + 1} آماده شد", "done", media=[picture, row["clip"]])
            except Exception as exc:
                log.warning("character scene %d clip failed: %s", index + 1, str(exc)[:200])
                hooks.note(f"scene-{index + 1}", f"کلیپ صحنهٔ {index + 1} ساخته نشد؛ همان ژست با حرکت آرام دوربین می‌آید", "done", str(exc)[:300], media=[picture])
        out[index] = row

    contexts = [contextvars.copy_context() for _ in film.scenes]    # identity (bill) and the reuse-only switch go with every worker
    with ThreadPoolExecutor(max_workers=ch.POSE_WORKERS) as pool:
        list(pool.map(lambda i: contexts[i].run(one, i), range(len(film.scenes))))
    return [r or {"picture": str(folder / character["reference"]), "clip": None} for r in out]


# ── compose ─────────────────────────────────────────────────────────────────

def project(work: Path, film: Film, timeline: dict, media: list[dict], sheet: ch.Sheet) -> Path:
    from creative import claude_motion as cm
    src, public = work / "src", work / "public"
    for sub in (src, public / "media", public / "fonts"):
        sub.mkdir(parents=True, exist_ok=True)
    for name in ("Root.tsx", "Video.tsx"):
        shutil.copy2(KIT / "src" / name, src / name)
    shutil.copy2(cm.KIT / "src" / "index.ts", src / "index.ts")
    shutil.copy2(cm.KIT / "render.mjs", work / "render.mjs")
    shutil.copy2(cm.KIT / "tsconfig.json", work / "tsconfig.json")
    faces = []
    for weight, source in cm._font_files("doran" if cm._font_files("doran") else cm.choose_font("", "doran")):
        shutil.copy2(source, public / "fonts" / source.name)
        faces.append({"file": source.name, "weight": weight if " " in weight else weight.split()[0]})
    items = []
    for s, row, scene in zip(timeline["scenes"], media, film.scenes):
        picture = Path(row["picture"])
        still_name = f"{s['id']}_pose{picture.suffix}"
        shutil.copy2(picture, public / "media" / still_name)
        item = {"id": s["id"], "kind": "still", "file": "", "still": still_name, "rate": 1.0, "word": scene.word.strip(), "cue": cue(s, scene.moment),
                "place": scene.place}
        if row.get("clip") and Path(row["clip"]).is_file():
            video = Path(row["clip"])
            shutil.copy2(video, public / "media" / f"{s['id']}_clip.mp4")
            last = _last_frame(video)
            shutil.copy2(last, public / "media" / f"{s['id']}_last.jpg")
            span = max(0.5, s["end"] - s["start"])
            item.update(kind="clip", file=f"{s['id']}_clip.mp4", still=f"{s['id']}_last.jpg", rate=round(max(0.75, min(1.0, ch.CLIP_SECONDS / span)), 3))
        items.append(item)
    plan = {"items": items, "faces": faces, "palette": {"bg": sheet.background, "accent": sheet.accent, "text": "#ffffff", "shadow": sheet.shadow}}
    (src / "character.json").write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
    (src / "timing.json").write_text(json.dumps({k: v for k, v in timeline.items() if k != "audio"}, ensure_ascii=False), encoding="utf-8")
    (src / "Scenes.tsx").write_text("export {};\n", encoding="utf-8")      # the cloud worker's Claude-motion renderer insists the project has this file
    link = work / "node_modules"
    if not link.exists():
        link.symlink_to(cm.REMOTION / "node_modules")
    return work


def stills(work: Path, timeline: dict) -> tuple[bool, str, list[tuple[str, Path]]]:
    from creative import claude_motion as cm
    plan = json.loads((work / "src" / "character.json").read_text())
    times = []
    for s, item in zip(timeline["scenes"], plan["items"]):
        t = s["start"] + min(item["cue"] + 0.7, max(0.4, s["end"] - s["start"] - 0.3))
        times.append((s["id"], round(t, 2)))
    shutil.rmtree(work / "stills", ignore_errors=True)
    ok, detail = cm._node(work, ["stills", *[f"{t:g}" for _, t in times]], timeout=480)
    return ok, detail, [(label, work / "stills" / f"s_{t:g}.jpg") for label, t in times if (work / "stills" / f"s_{t:g}.jpg").is_file()]


# ── the film ────────────────────────────────────────────────────────────────

def _fingerprint(record: dict) -> str:
    return hashlib.sha256(json.dumps([record.get("request", ""), record.get("context", ""), record.get("answers", [])], ensure_ascii=False).encode()).hexdigest()[:16]


def build(directory: Path, record: dict, hooks, *, change: str = "") -> dict:
    """Make (or revise) the character film into directory/work. Returns {"video", "direction", "timing", "stills", "notes"} like the other engines.
    record["character_reuse_only"]: finish with the pictures and clips already made (a missing pose falls back to the reference, a missing clip to its
    pose); nothing new is ordered, except a clip job already submitted and paid for."""
    from brain import jarvis_media
    token = jarvis_media.reuse_only.set(bool(record.get("character_reuse_only")))
    try:
        return _build(directory, record, hooks, change=change)
    finally:
        jarvis_media.reuse_only.reset(token)


def _build(directory: Path, record: dict, hooks, *, change: str = "") -> dict:
    from creative import claude_motion as cm

    def check():
        if hooks.cancelled():
            raise cm.Cancelled()

    state_file = directory / "claude_motion.json"
    saved = json.loads(state_file.read_text()) if state_file.is_file() else {}
    if not saved.get("character_film"):
        saved = {}
    ckpt_file = directory / "checkpoint.json"
    fp = _fingerprint(record)
    ckpt: dict = {}
    if not change and ckpt_file.is_file():
        try:
            data = json.loads(ckpt_file.read_text())
            ckpt = data if data.get("fp") == fp and data.get("character_film") else {}
        except (OSError, ValueError):
            ckpt = {}

    def checkpoint(**parts):
        current = {"fp": fp}
        try:
            old = json.loads(ckpt_file.read_text()) if ckpt_file.is_file() else {}
            if old.get("fp") == fp:
                current.update(old)
        except (OSError, ValueError):
            pass
        current.update(parts)
        ckpt_file.write_text(json.dumps(current, ensure_ascii=False))

    # 1. the character
    folder = ch.folder_of(directory)
    hooks.progress(3, "دارم کاراکتر را آماده می‌کنم.")
    own = ch.own_picture(record)
    existing = ch.load(folder)
    character = ch.design(folder, record["request"], picture=None if existing else own, note=hooks.note, style=record.get("style", ""))
    if existing:
        hooks.note("character", f"کاراکتر همین چت دوباره استفاده می‌شود: {existing['sheet'].get('name') or 'کاراکتر'}", "done",
                   media=[folder / existing["reference"]])
    sheet = ch.Sheet.model_validate(character["sheet"])
    check()

    # 2. the script
    if ckpt.get("film"):
        film = Film.model_validate(ckpt["film"])
        hooks.note("script", f"ادامه از متن قبلی: «{film.title}»، {len(film.scenes)} صحنه", "done")
    else:
        previous = Film.model_validate(saved["film"]) if (change and saved.get("film")) else None
        hooks.note("script", "کارگردان دارد متن فیلم را می‌نویسد: برای هر جمله کلمهٔ بزرگ، ژست و حرکت کاراکتر")
        hooks.progress(8, "دارم متن و ژست‌های صحنه‌ها را می‌نویسم.")
        if previous and cm.voice_only_change(change):
            film = previous
        else:
            film = write_film(record["request"], sheet, context=record.get("context", ""), style=record.get("style", ""), answers=record.get("answers"), previous=previous, change=change)
        if film.questions and not film.scenes:
            return {"questions": film.questions}
        hooks.note("script", f"متن آماده شد: «{film.title}»، {len(film.scenes)} صحنه", "done",
                   "\n".join(f"{i}. {s.line}\n   کلمه: {s.word} — ژست: {s.pose}\n   حرکت: {s.motion}" for i, s in enumerate(film.scenes, 1)))
        checkpoint(character_film=True, film=film.model_dump())
    check()
    clips = os.environ.get("CHARACTER_CLIPS", "1").strip().lower() not in {"0", "off", "false", "no"} and not record.get("character_stills")
    n = len(film.scenes)

    # 3. voice first: no picture or clip is paid for until the narration exists (an empty voice account must not leave paid clips behind a film that cannot finish)
    hooks.progress(12, "دارم نریشن را می‌سازم.")
    saved_voice = directory / "voice" / "timeline.json"
    voice_key = {"lines": [s.line for s in film.scenes], "voice": record.get("voice_id", "")}
    timeline = None
    try:                                    # a resumed run keeps the narration it already paid for (same lines, same voice, every take still on disk)
        kept = json.loads(saved_voice.read_text(encoding="utf-8"))
        if kept.get("key") == voice_key and all(Path(a["path"]).is_file() for a in kept["timeline"]["audio"]):
            timeline = kept["timeline"]
            for s, line in zip(film.scenes, kept.get("polished") or []):
                s.line = line
    except (OSError, ValueError, KeyError, TypeError):
        timeline = None
    if timeline is None:
        hooks.note("speech", "دارم متن را برای گوینده آماده می‌کنم")
        polished = cm.polish_speech([s.line for s in film.scenes])
        for s, line in zip(film.scenes, polished):
            s.line = line
        timeline = voice(film, directory / "voice", record, hooks)
        try:
            saved_voice.write_text(json.dumps({"key": voice_key, "polished": [s.line for s in film.scenes], "timeline": timeline}, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass
    hooks.note("voice", f"نریشن آماده شد: {timeline['total']:.1f} ثانیه، {len(timeline['scenes'])} جمله", "done")
    check()

    # 4. scenes (pictures and clips already made are taken from disk, never paid again)
    hooks.note("scenes", f"دارم {n} صحنه را می‌سازم: ژست کاراکتر از روی تصویر مرجع" + (" و بعد کلیپ متحرک هر ژست (MiniMax H3)" if clips else ""))
    hooks.progress(20, "دارم صحنه‌های کاراکتر را می‌سازم.")
    box: dict = {}

    def scenes_job():
        try:
            box["media"] = make_scenes(folder, character, film, hooks, clips=clips)
        except Exception as exc:
            box["error"] = exc

    from threading import Thread
    worker = Thread(target=contextvars.copy_context().run, args=(scenes_job,), daemon=True, name="character-scenes")
    worker.start()
    while worker.is_alive():
        worker.join(timeout=3)
        if hooks.cancelled():
            worker.join()                    # jobs already sent are paid: let them finish and land on disk, so a restart picks them up instead of paying again
            check()
    if box.get("error"):
        raise box["error"]
    media = box["media"]
    moving = sum(1 for m in media if m.get("clip"))
    hooks.note("scenes", f"{n} صحنه آماده شد ({moving} کلیپ متحرک" + (f"، {n - moving} تصویر ثابت با حرکت دوربین" if n - moving else "") + ")", "done")
    checkpoint(character_film=True, film=film.model_dump(), media=media)
    check()

    # 5. compose
    work = directory / "work"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    project(work, film, timeline, media, sheet)
    hooks.note("build", "دارم صحنه‌ها را کنار هم می‌گذارم و از هر صحنه عکس می‌گیرم")
    hooks.progress(55, "دارم فیلم را می‌چینم.")
    ok, detail, built = cm.patient_stills(lambda: stills(work, timeline), hooks.note)
    if not ok:
        raise RuntimeError("the character film did not build: " + detail[:300])
    hooks.note("build", f"فیلم چیده شد و از {len(built)} صحنه عکس گرفته شد", "done")
    if hooks.snapshots:
        try:
            hooks.snapshots(built, [s.line for s in film.scenes])
        except Exception:
            log.warning("character snapshots could not be published", exc_info=True)
    check()

    direction = cm.Direction(title=film.title, summary=film.summary)
    state_file.write_text(json.dumps({"character_film": True, "film": film.model_dump(), "media": media,
                                      "direction": {"title": film.title, "summary": film.summary}}, ensure_ascii=False))
    ckpt_file.unlink(missing_ok=True)
    (work / "pending.json").write_text(json.dumps({"timing": timeline, "stills": [[label, str(path)] for label, path in built], "notes": [], "character": True},
                                                  ensure_ascii=False, default=str))
    (work / "out").mkdir(exist_ok=True)

    # 6. render
    hooks.note("render", f"دارم {timeline['total']:.1f} ثانیه ویدیو را رندر می‌کنم")
    hooks.progress(66, "دارم ویدیو را رندر می‌کنم.")
    if not cm._cloud_render(work, hooks):
        if os.environ.get("CLAUDE_MOTION_RENDER", "server").strip().lower() == "defer":
            hooks.note("render", "پروژه آماده است؛ رندر بیرون از این سرور انجام می‌شود", "active")
            return {"deferred": True, "direction": direction, "timing": timeline, "stills": built, "notes": []}
        hooks.note("render", "رندر ابری در دسترس نبود؛ این ویدیو روی خود سرور رندر می‌شود", "active")

        def on_line(line: str) -> None:
            if line.startswith("PROGRESS"):
                try:
                    hooks.progress(66 + int(int(line.split()[1]) * 0.28), f"رندر: {line.split()[1]}٪")
                except (ValueError, IndexError):
                    pass

        ok, detail = cm._node(work, ["video", "out/video.mp4"], timeout=240 + timeline["total"] * 25, on_line=on_line)
        if not ok:
            raise RuntimeError("render failed: " + detail[:300])
    check()
    return finish(work, timeline, built, hooks) | {"direction": direction, "timing": timeline, "stills": built, "notes": []}


def finish(work: Path, timeline: dict, built: list[tuple[str, Path]], hooks) -> dict:
    """work/out/video.mp4 + the voice and the studio's music bed → work/motion.mp4 and thumb.jpg."""
    from creative import claude_motion as cm
    return cm.finish(work, timeline, built, hooks)
