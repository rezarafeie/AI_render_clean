"""Which engine a chat runs on decides how its films are written (2026-12-11, the owner's call):
Lite = «balanced» (direction, layout and review on Opus; drawn elements and graphics code on Sonnet, which Jarvis caches),
Pro / Claude = Opus everywhere. Every send records the chat's engine here; a job's model calls carry the chat id, so any pipeline can ask.
Kill switch: <JOBS_DIR>/lite_balanced_off makes every engine Opus-first again, with no deploy."""
from __future__ import annotations

import re
from pathlib import Path


def _root() -> Path:
    from app.config import settings
    return Path(settings.JOBS_DIR) / "engine_mode"


def remember(conversation_id: str, mode: str) -> None:
    try:
        if not re.fullmatch(r"[A-Za-z0-9_-]{6,64}", conversation_id or ""):
            return
        root = _root()
        root.mkdir(parents=True, exist_ok=True)
        (root / conversation_id).write_text(mode)
    except Exception:
        pass


def of(conversation_id: str | None) -> str | None:
    """The chat's engine (lite / pro / claude …); None when unknown (no chat, or a chat from before 2026-12-11)."""
    if not conversation_id or not re.fullmatch(r"[A-Za-z0-9_-]{6,64}", conversation_id):
        return None
    try:
        return (_root() / conversation_id).read_text().strip() or None
    except Exception:
        return None


def balanced() -> bool:
    """True when the current call belongs to a Lite chat (a chat of unknown engine counts as Lite, the default engine)."""
    try:
        from app.config import settings
        if (Path(settings.JOBS_DIR) / "lite_balanced_off").exists():
            return False
        from brain.lm_gateway import conversation_context
        cid = conversation_context.get()
    except Exception:
        return False
    if not cid:
        return False
    return (of(cid) or "lite") == "lite"
