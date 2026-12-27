"""What a storyboard job has prepared so far (pictures, narration, clips), for the chat's step log. Reads files only; nothing is generated."""
from __future__ import annotations

import json
import shutil
import re
from pathlib import Path

SERVABLE = {".jpg", ".jpeg", ".png", ".webp", ".mp3", ".wav", ".m4a", ".mp4", ".webm"}
RENDER_STAGES_FA = {
    "building mlt": "آماده‌سازی برنامهٔ رندر", "rendering": "رندر صحنه‌ها", "rendering motion scenes": "رندر موشن‌گرافیک صحنه‌ها",
    "adding poster to video": "افزودن پوستر به ویدیو", "checking export": "بررسی فایل خروجی",
    "reviewing creative output": "بازبینی کیفیت خلاقانهٔ خروجی", "checking reference fidelity": "بررسی تطابق با مرجع",
    "reviewing motion scenes": "بازبینی کیفیت صحنه‌های موشن", "designing motion scenes": "طراحی صحنه‌های موشن توسط طراح",
}


def render_detail(message) -> str:
    text = str(message or "").strip()
    return RENDER_STAGES_FA.get(text.lower(), text if any("؀" <= c <= "ۿ" for c in text) else "")


def _safe(job_dir: Path, value) -> str | None:
    try:
        path = Path(str(value))
        path = (path if path.is_absolute() else job_dir / path).resolve()
        root = job_dir.resolve()
        if root in path.parents and path.is_file() and path.suffix.lower() in SERVABLE and not path.name.startswith("."):
            return path.relative_to(root).as_posix()
    except (OSError, ValueError):
        pass
    return None


def collect(job_dir: Path, scenes: list[dict], checkpoint: dict | None = None) -> list[dict]:
    """One entry per prepared file: {kind: image|video|motion|audio, scene (1-based), label, file, duration_s?, text?}."""
    checkpoint = checkpoint or {}
    media = {m.get("scene_index"): m for m in checkpoint.get("media", []) if isinstance(m, dict)}
    voice = {n.get("scene_index"): n for n in checkpoint.get("narration", []) if isinstance(n, dict)}
    out: list[dict] = []
    for position, scene in enumerate(scenes):
        index = scene.get("index", position)
        number = (index if isinstance(index, int) else position) + 1
        image = _safe(job_dir, scene["source_asset"]) if scene.get("source_asset") else None
        if image:
            out.append({"kind": "image", "scene": number, "label": f"تصویر صحنهٔ {number}", "src": image})
        clip = media.get(index)
        file = _safe(job_dir, clip.get("file_path")) if clip else None
        if file:
            motion = scene.get("motion_engine") == "motion_so"
            out.append({"kind": "motion" if motion else "video", "scene": number,
                        "label": f"{'کلیپ موشن' if motion else 'کلیپ'} صحنهٔ {number}", "src": file,
                        "duration_s": clip.get("duration_s")})
        said = voice.get(index)
        file = _safe(job_dir, said.get("file_path")) if said else None
        if file:
            out.append({"kind": "audio", "scene": number, "label": f"نریشن صحنهٔ {number}", "src": file,
                        "duration_s": said.get("duration_s"), "text": str(said.get("narration_text") or "")[:240]})
    return out


def from_job(job_dir: Path) -> list[dict]:
    try:
        scenes = json.loads((job_dir / "storyboard.json").read_text()).get("scenes", [])
    except (OSError, ValueError):
        return []
    try:
        checkpoint = json.loads((job_dir / "generated" / "generation_checkpoint.json").read_text())
    except (OSError, ValueError):
        checkpoint = {}
    return collect(job_dir, scenes, checkpoint)


def summary(assets: list[dict]) -> str:
    count = lambda kind: sum(1 for a in assets if a["kind"] == kind)
    parts = [f"{n} {name}" for kind, name in (("image", "تصویر"), ("video", "کلیپ"), ("motion", "کلیپ موشن"), ("audio", "فایل صوتی نریشن")) if (n := count(kind))]
    return "، ".join(parts)


def talking_notes(job_dir: Path) -> list[dict]:
    """The log lines of a talking reel (see app.talking_reel.note): text, detail, stage, done, and optional preview frames."""
    try:
        return list(json.loads((job_dir / "talking_notes.json").read_text()).get("notes") or [])
    except (OSError, ValueError):
        return []


def note_frames(job_dir: Path, note: dict) -> list[dict]:
    """A note's preview frames as prepared files for the step log (only files inside the job folder)."""
    out = []
    for frame in note.get("frames") or []:
        src = _safe(job_dir, frame.get("src"))
        if src:
            out.append({"kind": "image", "scene": frame.get("n"), "group": "پیش‌نمایش پنل‌های طراحی‌شده (پیش از رندر)", "label": frame.get("label") or "", "src": src})
    return out


_STILL = re.compile(r"s_\d+(?:\.\d+)?\.jpg")


def live_stills(job_dir: Path, variant: str | None, limit: int = 24) -> list[dict]:
    """The quality-check frames the premium / Talking 5 engine has made SO FAR, as prepared files for the step log (copies kept with the job: the engine wipes its own
    stills folder at the next build). Time order, spread over the reel when there are more than `limit`."""
    try:
        from app import talking_reel
        folder = talking_reel.stills_dir(job_dir, variant)
        if not folder.is_dir():
            return []
        files = sorted((f for f in folder.iterdir() if _STILL.fullmatch(f.name)), key=lambda f: float(f.name[2:-4]))
        if len(files) > limit:
            step = (len(files) - 1) / (limit - 1)
            files = [files[round(i * step)] for i in range(limit)]
        keep = job_dir / "preview_frames"
        keep.mkdir(exist_ok=True)
        out = []
        for n, f in enumerate(files, 1):
            target = keep / f"live_{int(f.stat().st_mtime)}_{f.name}"
            if not target.is_file():
                shutil.copy2(f, target)
            src = _safe(job_dir, target)
            if src:
                out.append({"kind": "image", "scene": n, "group": "فریم‌های ساخته‌شده تا اینجا", "label": f"ثانیهٔ {float(f.name[2:-4]):g}", "src": src})
        return out
    except Exception:
        return []


def review_frames(job_dir: Path, report: dict | None) -> list[dict]:
    """The frames the creative review looked at, as prepared files for the step log (one group, in time order)."""
    out: list[dict] = []
    for i, frame in enumerate((report or {}).get("frames") or [], 1):
        src = _safe(job_dir, frame.get("path")) if isinstance(frame, dict) else None
        if src:
            at = frame.get("time")
            out.append({"kind": "image", "scene": i, "group": "فریم‌های نمونهٔ بازبینی", "label": f"فریم {i}" + (f" · ثانیهٔ {at:g}" if isinstance(at, (int, float)) else ""), "src": src})
    return out


def render_stage(message) -> str:
    """The stage a running render job is really in, from the job's own message: only frame rendering is a render card; designing, subtitles and the checks are steps of the chat."""
    text = str(message or "").strip().lower()
    if re.search(r"[\u0600-\u06ff]", text):
        # The Claude engines write their own Persian messages: only «رندر» is frame rendering. Planning, cutting, graphics, checks and the sound mix are steps of the chat, never the render card.
        if "رندر" in text:
            return "rendering"
        for needle, stage in (("برنامه‌ریزی", "planning the edit"), ("برنامه ریزی", "planning the edit"), ("برش", "cutting the video"), ("گرافیک", "designing motion scenes"),
                              ("بررسی", "reviewing creative output"), ("میکس", "mixing sound"), ("زیرنویس", "adding subtitles")):
            if needle in text:
                return stage
        return "preparing the edit"
    if text.startswith("designing"):
        return "designing motion scenes"
    if text.startswith("adding subtitles"):
        return "adding subtitles"
    if text in {"checking export", "reviewing creative output", "checking reference fidelity", "reviewing motion scenes", "adding poster to video"}:
        return "reviewing creative output"
    return "rendering"


def design_notes(job_dir: Path) -> list[dict]:
    """The notes the motion designer wrote while it worked (see creative.reel_designer._progress)."""
    try:
        return list(json.loads((job_dir / "reel_design" / "progress.json").read_text()).get("notes") or [])
    except (OSError, ValueError):
        return []
