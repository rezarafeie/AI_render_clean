"""The film's endings are chosen for THIS video: the call to action's style and wording, and the logo's motion."""
from __future__ import annotations

import hashlib
import logging
import os
import re
from typing import Literal

from pydantic import BaseModel

log = logging.getLogger(__name__)

CTA_STYLES = ("card", "bubble", "dm", "stamp", "arrow")
LOGO_MOTIONS = ("ring", "slam", "orbit", "wipe")


class _Pick(BaseModel):
    cta_style: Literal["card", "bubble", "dm", "stamp", "arrow"] = "card"
    logo_motion: Literal["ring", "slam", "orbit", "wipe"] = "ring"
    lead: str = ""
    tail: str = ""


def _fallback(seed: str, cta: str) -> dict:
    h = int(hashlib.sha256(seed.encode()).hexdigest(), 16)
    keyed = bool(re.search(r"[«\"“][^»\"”]{1,30}[»\"”]", cta or ""))
    styles = CTA_STYLES if keyed else ("card", "arrow")
    return {"cta_style": styles[h % len(styles)], "logo_motion": LOGO_MOTIONS[(h // 7) % len(LOGO_MOTIONS)], "lead": "", "tail": ""}


def choose(topic: str, cta: str, brand_name: str, seed: str, previous: dict | None = None) -> dict:
    """{cta_style, logo_motion, lead, tail}; `lead`/`tail` are optional rewrites of the two lines around the key word (empty = as the person wrote it)."""
    if previous and previous.get("cta_style") in CTA_STYLES and previous.get("logo_motion") in LOGO_MOTIONS:
        return previous
    pick = _fallback(seed, cta)
    if not (cta or brand_name):
        return pick
    try:
        from creative import llm
        system = ("You are the art director of a short vertical video. Choose how its ENDING looks, for THIS video's topic and mood (never a habit): "
                  "cta_style: card (calm centred card with the key word in a frame) | bubble (a comment box where the key word is typed, then sent) | "
                  "dm (the key word is commented, then the link arrives as a direct message) | stamp (the key word slams in huge, energetic) | "
                  "arrow (an arrow bounces down to the comments). "
                  "logo_motion: ring (a ring draws around a rising logo: premium, calm) | slam (the logo slams in with a shock ring: bold) | "
                  "orbit (dots orbit and settle around the logo: friendly, tech) | wipe (the logo is revealed by a sweeping bar: editorial, clean). "
                  "lead: a short Persian line above the key word (max 28 chars, e.g. 'زیر همین ویدیو بنویس'; make it fit the topic; empty = default). "
                  "tail: a short Persian line under it saying what the viewer gets (max 70 chars; keep the person's own meaning and every fact; empty = their text). "
                  'Return strict JSON {"cta_style","logo_motion","lead","tail"}.')
        user = f"TOPIC / WHAT IS SAID (start):\n{topic.strip()[:1200]}\n\nTHE PERSON'S CALL TO ACTION:\n{cta.strip()[:300] or '-'}\n\nBRAND NAME: {brand_name or '-'}"
        got = llm.ask(_Pick, system, user, route=os.environ.get("CLAUDE_MOTION_ROUTE", "motion_graphic_planner"), tokens=400, attempts=2)
        pick = {"cta_style": got.cta_style, "logo_motion": got.logo_motion, "lead": got.lead.strip()[:28], "tail": got.tail.strip()[:90]}
    except Exception as exc:
        log.warning("ending style model call failed: %s", str(exc)[:200])
    return pick
