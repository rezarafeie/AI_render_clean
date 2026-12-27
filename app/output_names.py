"""A downloadable video's file name comes from what the video is about (its hook or title), never from the engine that made it."""
from __future__ import annotations

import re

GENERIC = re.compile(r"^(talking[ _-]?reel|reel|video|output|export|premium|motion|studio|ویدیو|خروجی|نسخه)\b", re.I)


_cache: dict[str, str] = {}


def _english(text: str) -> str:
    """2–4 lowercase English words for a (usually Persian) title, from a small model call; "" when it cannot be had."""
    key = text.strip()[:200]
    if key in _cache:
        return _cache[key]
    out = ""
    try:
        import os
        from pydantic import BaseModel
        from creative import llm

        class _Name(BaseModel):
            name: str = ""

        pick = llm.ask(_Name, "Turn the video title into a short English file name: 2 to 4 lowercase words (translate; for a name use its usual English "
                       'spelling). Return strict JSON {"name": "word-word-word"}.', key,
                       route=os.environ.get("CLAUDE_MOTION_ROUTE", "motion_graphic_planner"), tokens=80, attempts=1)
        out = re.sub(r"[^a-z0-9]+", "-", str(pick.name).lower()).strip("-")[:40]
    except Exception:
        out = ""
    _cache[key] = out
    return out


def stem(*candidates: object, version: int = 0, limit: int = 40) -> str:
    """First usable candidate as an English file stem (Latin titles are kept, others translated); "" when none is usable."""
    suffix = f"-v{version}" if version > 1 else ""
    for value in candidates:
        text = " ".join(re.sub(r"[^\w\s\u200c]|_", " ", str(value or ""), flags=re.UNICODE).split())
        if not text or GENERIC.match(text):
            continue
        name = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:limit] if text.isascii() else _english(text)
        if name:
            return name.strip("-") + suffix
    return ""


def filename(fallback: str, *candidates: object, version: int = 0, suffix: str = ".mp4") -> str:
    name = stem(*candidates, version=version)
    return (name or "video" + (f"-v{version}" if version > 1 else "")) + suffix
