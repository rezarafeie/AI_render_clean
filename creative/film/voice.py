"""The script read in one take, every phrase placed with the script's own silences, and the time at which each word is heard."""
from __future__ import annotations

import re
from pathlib import Path

LEAD, GAP, TAIL = 0.25, 0.12, 0.9


def _words(text: str, starts: list[float], dur: float) -> list[dict]:
    out, at = [], 0
    for m in re.finditer(r"\S+", text):
        out.append({"w": m.group(0), "t": starts[min(m.start(), len(starts) - 1)]})
    for a, b in zip(out, out[1:] + [{"t": dur}]):
        a["e"] = round(min(b["t"], dur), 3)
    return out


def read(script: dict, folder: Path, *, voice: str = "", pronunciations: dict | None = None, route: str) -> dict:
    """{"total", "phrases": [{"say","see","text","at","dur","words":[{"w","t","e"}] (film seconds)}], "clips": [{"path","at"}], "voice"}"""
    from brain import localize
    from creative.audio import narrate, persian, pronounce
    phrases = script["phrases"]
    spoken = [i for i, p in enumerate(phrases) if (p.get("say") or "").strip()]
    texts = [persian.speakable(phrases[i]["say"], pronunciations or {}).strip() for i in spoken]
    texts = pronounce.prepare(texts, route=route)
    voice, model = localize._cast(" ".join(texts), voice)
    takes = dict(zip(spoken, narrate.narrate(texts, voice, model, folder)))
    cursor, rows, clips = LEAD, [], []
    for i, p in enumerate(phrases):
        pause = max(0.0, min(3.0, float(p.get("pause") or 0)))
        row = {"say": p.get("say", ""), "see": p.get("see", ""), "text": p.get("text", ""), "at": round(cursor, 3)}
        if i == len(phrases) - 1 and i not in takes:
            pause = max(pause, 2.8)                      # the closing picture has to be read
        if i in takes:
            take = takes[i]
            row["dur"] = take["dur"]
            shown = p["say"].split()
            heard = _words(take["text"], take["starts"], take["dur"])
            # the film shows the script's spelling; the voice may read a vowelled one: same number of words = same places
            row["words"] = [{"w": shown[k] if len(shown) == len(heard) else h["w"], "t": round(cursor + h["t"], 3), "e": round(cursor + h["e"], 3)} for k, h in enumerate(heard)]
            clips.append({"path": take["path"], "at": round(cursor, 3)})
            cursor += take["dur"] + GAP + pause
        else:
            row["dur"], row["words"] = pause, []
            cursor += pause
        rows.append(row)
    return {"total": round(cursor + (TAIL if phrases and i in takes else 0.4), 2), "phrases": rows, "clips": clips, "voice": voice}
