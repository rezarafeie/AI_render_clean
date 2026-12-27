"""Which film engine makes a new film: decided by a model from what the person wants AND what they gave, never from single words.

The person may never say «کاراکتر», «ووکس» or «معرفی»: they may link a reel and say «شبیه این», attach a picture of their mascot, or describe the film in
their own words. The studio's understanding step (one model call that already reads the request and everything linked or attached) picks the engine
together with the kind of work; this module holds what it is told about the engines and turns its answer into the film's flags. The word rules each
engine has (`wanted()`) only decide when that step could not answer.
"""
from __future__ import annotations

import logging
from typing import Literal

from pydantic import BaseModel, ConfigDict

log = logging.getLogger(__name__)

ENGINES = ("motion", "vox", "intro", "character_film", "character_in_motion")


class Choice(BaseModel):
    model_config = ConfigDict(extra="ignore")
    engine: Literal["motion", "vox", "intro", "character_film", "character_in_motion"]
    intro_kind: Literal["story", "reel", "presenter", "film3d", ""] = ""
    reason: str = ""


# What each film engine makes: read by the studio's ONE understanding step (app/studio_orchestrator._resolved_intent), which picks the engine together
# with the kind of work. No separate call is made for it.
ENGINE_GUIDE = (
    'film_engine (only when intent is motion_graphic; decide from what the person wants made and from `grounding` — the reference reel\'s frames, style '
    'and words, the linked pages, what the attached pictures show — in any wording, the person rarely names an engine): '
    'motion = the default: animated motion graphics drawn in code (kinetic typography, icons, shapes, charts, UI, product photos in designed scenes, ads, '
    'announcements, explainers in a flat/vector or photo-collage design); choose it whenever nothing below clearly fits. '
    'vox = a researched documentary explainer of a real topic (a Vox-style video essay: story, facts, sources, maps, archive photos), or the reference is that kind of film. '
    'intro = an introduction film of a brand, business, person or product line (showreel, «ما کی هستیم»); intro_kind: presenter when a video of a person '
    'speaking is attached as footage, film3d for a cinematic 3D intro, reel for a short punchy brand reel, else story. '
    'character_film = the film IS a recurring 3D character acting it out: the same rendered character (a person, an animal, a mascot, a food with a face) in '
    'every scene in a new pose with one big word on screen, like fitness/food reels of 3D cartoon characters; choose it when the person wants a character to '
    'carry the film, when the reference reel is made of such a character and the person wants one like it (even with a different character, e.g. «یه خانم '
    'جایگزینش کن»), or when they attach their mascot and want it to act out the message. '
    'character_in_motion = a motion-graphics film in which the person\'s character or mascot is one element among typography, icons and charts. '
    'engine_reason: one short Persian sentence the person will read about why.'
)


def apply(record: dict, choice: Choice, *, footage: dict | None = None) -> dict:
    """The choice as the record's engine flags (the same flags the word rules set), replacing what the word rules guessed."""
    for key in ("intro", "intro_footage", "vox", "character_mode", "character_clips"):
        record.pop(key, None)
    if choice.engine == "vox":
        record["vox"] = True
    elif choice.engine == "intro":
        kind = choice.intro_kind or ("presenter" if footage else "story")
        if kind == "presenter" and not footage:
            kind = "story"
        record["intro"] = kind
        if footage:
            record["intro_footage"] = str(footage["path"])
    elif choice.engine == "character_film":
        record["character_mode"] = "hand_off"          # the character acts in a film the Claude-motion directors compose (its poses and moving clips are their footage)
        record["character_clips"] = True
    elif choice.engine == "character_in_motion":
        record["character_mode"] = "hand_off"
    record["engine_choice"] = {"engine": choice.engine, "intro_kind": record.get("intro", ""), "reason": choice.reason[:300]}
    return record
