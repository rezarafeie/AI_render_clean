"""The film's drawn elements, made one by one by an illustrator that SEES its own work (2026-12-24, the owner: elements were drawn blind, came out small, thin
or wrong, and every call carried 20-70K tokens of context).

    plan(direction)                  -> the art language and the element list (one short call)
    draw(direction, sheet, folder)   -> {name: code}: rendered alone on a sheet (no model), looked at once, corrected with small search/replace edits
    module(sheet, parts)             -> art.tsx
    api(sheet)                       -> names, props and sizes: all a scene designer needs (never the code)

One contract for every element, so a scene can place any of them without reading its code:
    <Name w={760} p={0..1} t={seconds} />     an <svg> exactly w wide with the element's own aspect ratio; p plays its action, t its idle life.
"""
from __future__ import annotations

import base64
import json
import logging
import re
import shutil
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

log = logging.getLogger(__name__)
PER_CALL = 3
# One look, then small edits: a second look cost 27K tokens and changed nothing visible (test 2026-12-24), and a rewrite of the whole element was the dearest call.


class Element(BaseModel):
    model_config = ConfigDict(extra="ignore")
    name: str
    role: str = "hero"        # hero | satellite
    aspect: float = 1.0       # width / height
    what: str = ""            # the object and its parts
    action: str = ""          # what p = 0, 0.5, 1 look like
    anchors: dict = Field(default_factory=dict)      # named contact points, in the element's own 1000-wide drawing units


class Sheet(BaseModel):
    model_config = ConfigDict(extra="ignore")
    language: str = ""
    palette: dict = Field(default_factory=dict)
    backdrop: dict = Field(default_factory=dict)
    elements: list[Element] = Field(default_factory=list)


PLAN = """You are the art director of ONE vertical motion film. From its storyboard decide the drawn elements and the art language they share.
Return strict JSON {"language": "...", "palette": {"name": "#hex"}, "backdrop": {"pattern": "none|dots|grid|rays", "color": "#hex", "glow": [{"x": 540, "y": 900, "r": 700,
"color": "#hex"}]}, "elements": [{"name": "PascalCase", "role": "hero|satellite", "aspect": 1.2, "what": "...", "action": "...", "anchors": {"tip": [980, 200]}}]}.
Write briefly: `what` at most 35 words, `action` at most 25.
- RECOGNISABLE WITHOUT A LABEL (the rule that decides everything): each element is one real, everyday object whose silhouette alone tells what it is (a cup, a padlock, a
  key, a coffee bean, a sleepy face, a bed). Never a ball, blob, drop, bead, box, abstract molecule, "receptor", particle, node or a shape with eyes. When the storyboard
  names something abstract or invisible, choose the familiar object that behaves the same way, and use it in every scene.
- As FEW as the story needs (2 to 6): the same element is reused in many scenes. No text, backdrop, map or shadow elements, no real brand logos.
- action: what visibly changes from p=0 to p=1 (the lid opens, the eyes close, the liquid drains); the object is complete and recognisable at EVERY p. Moving, turning,
  growing and entering are done by the scene, never by the element. "none" when nothing changes.
- anchors: only for parts that touch another element or must be pointed at: {"keyhole": [500, 640]} in units of the element's own drawing (1000 wide, 1000/aspect
  high, origin top left). Contact is made by laying one element's anchor on another's.
- aspect = width / height of the object itself.
- palette: 6 to 10 named colours with light, mid and dark tones; things keep their true local colours (coffee is brown, leaves green), readable on the background.
- language: 1-2 sentences: shapes, volume, light direction, outline or none, level of detail."""

DRAW = """You are a senior illustrator who draws in SVG inside React (TypeScript). You draw SOME elements of one film; they are seen on a phone at 600-900 px wide.
Return ONLY code between these two marker lines, no imports, no markdown:
=====FILE=====
<the code>
=====END=====
For each element exactly one top-level statement, everything it needs inside it (helpers, <defs>):
export const Name: React.FC<El> = ({w = 760, p = 1, t = 0}) => { ... };
Already in scope: React, interpolate, Easing, evolvePath, C (the palette, C.name), clamp(x) 0..1, ease(x) smooth 0..1, seg(p, a, b) = eased progress of p from a to b,
type El = {w?: number; p?: number; t?: number}.
- Return one <svg width={w} height={w / aspect} viewBox="0 0 1000 H"> with H = 1000 / aspect. The drawing FILLS the viewBox (90%+ of its width or height, 20 units of
  margin at most) and never leaves it, at any p.
- p drives the action exactly as described; t (seconds) adds a small idle life inside the object with Math.sin (steam, a blink). Everything is a pure function of
  p and t; at every p the object is complete and recognisable: no hooks, Math.random, Date, foreignObject, images, text, blur filters or CSS animation.
- An ANCHOR in the spec is a point of the drawing: that part of the object must be exactly there.
- Every id in <defs> starts with the element's name.
CRAFT: like a good editorial illustration, not a diagram or an icon: a true silhouette with correct proportions (construct curves with C/S/A path commands), 3 tones
per material (light, mid, dark) through gradients and separate shade shapes, one light from the top left, a rim or highlight, a soft contact shadow as a radial
gradient ellipse only for things that stand on the ground, 3 to 6 telling details. True local colours. At most about 45 lines per element. Parts that belong together touch; nothing floats; something in front of something else really covers it."""

LOOK = """You drew these elements for a film, blind. The image shows each one alone on the film's background: one row per element, three moments p = 0, 0.5, 1; red crosses
in the first cell mark its anchors. Judge as a strict art director: (1) without its name, would anybody say what it is? (2) proportions, overlaps, perspective: nothing
broken, detached, cut or floating? (3) does it fill its cell, with volume and contrast? (4) is the action visible across the moments? (5) is each red cross on the part it
names? (6) true local colours?
Fix ONLY what is wrong, with small edits, not by rewriting. Answer:
=====FILE=====
<<<<
exact lines copied from the code (short, unique)
====
the new lines
>>>>
=====END=====
with one block per edit. Only an element that cannot be recognised at all is written again, as a full `export const Name...` statement between the same markers. When all are
good, put only `// ok` between the markers."""

HEADER = """import React from 'react';
import {interpolate, Easing, useCurrentFrame} from 'remotion';
import {evolvePath} from '@remotion/paths';
export type El = {w?: number; p?: number; t?: number};
const clamp = (x: number) => Math.max(0, Math.min(1, x));
const ease = (x: number) => { const v = clamp(x); return v * v * (3 - 2 * v); };
const seg = (p: number, a: number, b: number) => ease((p - a) / Math.max(0.0001, b - a));
"""


def _cm():
    from creative import claude_motion
    return claude_motion


def _storyboard(direction) -> str:
    return "\n".join(f"SCENE {i}: «{b.line}»\n  {b.plan}" for i, b in enumerate(direction.beats, 1))


def _film(direction, sheet: Sheet) -> str:
    return (f"FILM: {direction.title}\nBACKGROUND: {direction.theme.background}\nART LANGUAGE: {sheet.language}\nPALETTE (use as C.name): {json.dumps(sheet.palette)}")


def _spec(e: Element) -> str:
    return f"- {e.name}, aspect {e.aspect:g} (viewBox 0 0 1000 {round(1000 / e.aspect)})\n  what: {e.what}\n  action: {e.action or 'none'}" + (f"\n  anchors: {json.dumps(e.anchors)}" if e.anchors else "")


def plan(direction) -> Sheet:
    from creative import llm
    cm = _cm()
    user = (f"FILM: {direction.title}\nLOOK: {direction.look}\nTHEME: background {direction.theme.background}, ink {direction.theme.ink}, accent {direction.theme.accent}\n\n"
            f"{_storyboard(direction)}")
    cached = cm._part_get("elements-plan", PLAN, user)
    if cached:
        sheet = Sheet.model_validate_json(cached)
    else:
        with cm._long_call(240, 5000):
            sheet = cm._retrying(lambda: llm.ask(Sheet, PLAN, user, route=cm.ROUTE, tokens=5000, attempts=2))
        cm._part_put(sheet.model_dump_json(), "elements-plan", PLAN, user)
    return clean(sheet)


def clean(sheet: Sheet) -> Sheet:
    cm = _cm()
    seen, kept = set(), []
    for e in sheet.elements:
        if e.name in {"React", "Easing", "El", "C", "META", "Backdrop", *cm.KIT_NAMES}:
            e.name += "Art"                                    # a name the kit already uses (Photo, Badge...)
        if re.fullmatch(r"[A-Z][A-Za-z0-9]*", e.name) and e.name not in seen:
            seen.add(e.name)
            e.aspect = min(2.5, max(0.4, e.aspect or 1))
            e.anchors = {k: [float(v[0]), float(v[1])] for k, v in e.anchors.items()
                         if re.fullmatch(r"\w+", k) and isinstance(v, (list, tuple)) and len(v) == 2 and all(isinstance(n, (int, float)) for n in v)}
            kept.append(e)
    sheet.elements = kept[:8]
    sheet.palette = {re.sub(r"\W", "", k): v for k, v in sheet.palette.items() if re.fullmatch(r"#[0-9A-Fa-f]{3,8}", str(v)) and re.match(r"[A-Za-z]", k)}
    return sheet


def split(code: str) -> dict[str, str]:
    """Top-level `export const Name` statements of a reply."""
    found = list(re.finditer(r"^export const ([A-Z]\w*)\b", code, re.M))
    return {m.group(1): code[m.start():(found[i + 1].start() if i + 1 < len(found) else len(code))].strip() for i, m in enumerate(found)}


BACKDROP = """
export const Backdrop: React.FC = () => {
	const t = useCurrentFrame() / 30;
	const b = BACK as {pattern?: string; color?: string; glow?: {x: number; y: number; r: number; color: string}[]};
	const ink = b.color || '#888888';
	return (
		<div style={{position: 'absolute', left: 0, top: 0, width: 1080, height: 1920, overflow: 'hidden'}}>
			{(b.glow || []).map((g, i) => <div key={i} style={{position: 'absolute', left: g.x - g.r + Math.sin(t * 0.4 + i) * 40, top: g.y - g.r + Math.cos(t * 0.3 + i) * 40,
				width: g.r * 2, height: g.r * 2, background: `radial-gradient(circle, ${g.color} 0%, transparent 68%)`, opacity: 0.45}} />)}
			{b.pattern === 'dots' ? <div style={{position: 'absolute', left: -60, top: -60, width: 1200, height: 2040, opacity: 0.16, transform: `translateY(${(t * 6) % 54}px)`,
				backgroundImage: `radial-gradient(circle, ${ink} 3px, transparent 3.5px)`, backgroundSize: '54px 54px'}} /> : null}
			{b.pattern === 'grid' ? <div style={{position: 'absolute', left: -90, top: -90, width: 1260, height: 2100, opacity: 0.1, transform: `translateY(${(t * 6) % 90}px)`,
				backgroundImage: `linear-gradient(${ink} 2px, transparent 2px), linear-gradient(90deg, ${ink} 2px, transparent 2px)`, backgroundSize: '90px 90px'}} /> : null}
			{b.pattern === 'rays' ? <div style={{position: 'absolute', left: -760, top: -340, width: 2600, height: 2600, opacity: 0.07, transform: `rotate(${t * 1.5}deg)`,
				background: `repeating-conic-gradient(${ink} 0deg 9deg, transparent 9deg 18deg)`}} /> : null}
		</div>
	);
};
"""


def backdrop(sheet: Sheet) -> dict:
    raw, hexa = sheet.backdrop or {}, re.compile(r"#[0-9A-Fa-f]{3,8}")
    glow = []
    for g in (raw.get("glow") or [])[:2]:
        try:
            if hexa.fullmatch(str(g["color"])):
                glow.append({"x": float(g["x"]), "y": float(g["y"]), "r": min(1000.0, max(200.0, float(g["r"]))), "color": g["color"]})
        except (KeyError, TypeError, ValueError):
            continue
    return {"pattern": raw.get("pattern") if raw.get("pattern") in {"dots", "grid", "rays"} else "none",
            "color": raw["color"] if hexa.fullmatch(str(raw.get("color"))) else "#888888", "glow": glow}


def module(sheet: Sheet, parts: dict[str, str]) -> str:
    meta = {e.name: {"aspect": e.aspect, "anchors": e.anchors} for e in sheet.elements if e.name in parts}
    return (HEADER + f"export const C = {json.dumps(sheet.palette)} as Record<string, string>;\nexport const META = {json.dumps(meta)};\nconst BACK = {json.dumps(backdrop(sheet))};\n"
            + BACKDROP + "\n" + "\n\n".join(parts.values()) + "\n")


def api(sheet: Sheet) -> str:
    return "\n".join(f"- {e.name} ({e.role}): height = w / {e.aspect:g}. {e.what} | p: {e.action or 'none'}"
                     + (f" | anchors: {', '.join(f'{k} {v}' for k, v in e.anchors.items())}" if e.anchors else "") for e in sheet.elements)


def apply_edits(parts: dict[str, str], reply: str, wanted: set[str]) -> tuple[dict[str, str], int]:
    """The <<<< old ==== new >>>> edits of a reply, and any element it wrote again. An edit whose text is not found exactly once (spaces ignored) is skipped."""
    out, done = dict(parts), 0
    edits = re.findall(r"^<{4,}[^\n]*\n(.*?)\n={4,}[^\n]*\n(.*?)\n?>{4,}", reply, re.S | re.M)
    rest = re.sub(r"^<{4,}[^\n]*\n.*?>{4,}[^\n]*", "", reply, flags=re.S | re.M)
    for name, code in split(rest).items():
        if name in wanted:
            out[name], done = code, done + 1
    for old, new in edits:
        words = old.split()
        if not words:
            continue
        pattern = re.compile(r"\s+".join(re.escape(w) for w in words))
        hits = [(name, m) for name, code in out.items() if name in wanted for m in pattern.finditer(code)]
        if len(hits) != 1:
            log.info("element edit skipped: its text was found %d times", len(hits))
            continue
        name, m = hits[0]
        out[name] = out[name][:m.start()] + new.strip() + out[name][m.end():]
        done += 1
    return out, done


def render_sheet(direction, sheet: Sheet, parts: dict[str, str], folder: Path, crosses: bool = True) -> Path:
    """Every element alone, at p = 0, 0.5 and 1, on the film's background. Free: no model. Raises with the build error."""
    cm = _cm()
    shutil.rmtree(folder, ignore_errors=True)
    (folder / "src").mkdir(parents=True)
    (folder / "public").mkdir()
    shutil.copy2(cm.KIT / "render.mjs", folder / "render.mjs")
    shutil.copy2(cm.KIT / "tsconfig.json", folder / "tsconfig.json")
    (folder / "node_modules").symlink_to(cm.REMOTION / "node_modules")
    (folder / "src" / "art.tsx").write_text(module(sheet, parts), encoding="utf-8")
    shown = [e for e in sheet.elements if e.name in parts]
    cell, y, items = 680, 30, []
    for e in shown:
        width = min(620, 620 * e.aspect)
        marks = "".join(f"<div style={{{{position: 'absolute', left: {x * width / 1000 - 14:.0f}, top: {v * width / 1000 - 3:.0f}, width: 28, height: 6, background: 'red'}}}}/>"
                        f"<div style={{{{position: 'absolute', left: {x * width / 1000 - 3:.0f}, top: {v * width / 1000 - 14:.0f}, width: 6, height: 28, background: 'red'}}}}/>"
                        for x, v in e.anchors.values()) if crosses else ""
        for i, p in enumerate((0, 0.5, 1)):
            items.append(f"<div style={{{{position: 'absolute', left: {30 + i * cell + (620 - width) / 2:.0f}, top: {y}, outline: '1px dashed rgba(128,128,128,.35)'}}}}>"
                         f"<A.{e.name} w={{{width:.0f}}} p={{{p}}} t={{{i * 0.7}}}/>{marks if i == 0 else ''}</div>")
        y += round(width / e.aspect) + 40
    root = ("import React from 'react';\nimport {Composition} from 'remotion';\nimport * as A from './art';\n"
            f"const S: React.FC = () => <div style={{{{position: 'absolute', inset: 0, background: {json.dumps(direction.theme.background)}}}}}>\n" + "\n".join(items) + "\n</div>;\n"
            f"export const Root: React.FC = () => <Composition id=\"Main\" component={{S}} durationInFrames={{1}} fps={{30}} width={{{cell * 3 + 40}}} height={{{y}}}/>;\n")
    (folder / "src" / "index.ts").write_text("import {registerRoot} from 'remotion';\nimport {Root} from './root';\nregisterRoot(Root);\n", encoding="utf-8")
    (folder / "src" / "root.tsx").write_text(root, encoding="utf-8")
    ok, detail = cm._node(folder, ["stills", "0"], 150)
    out = folder / "stills" / "s_0.jpg"
    if not ok or not out.is_file():
        raise RuntimeError(detail[:1500])
    return out


def _ask(guide: str, content, tokens: int) -> str:
    """One code call, kept in the film's parts cache: a build that stops never pays for it twice."""
    cm = _cm()
    key = ("element", guide, json.dumps(content, ensure_ascii=False), tokens)
    hit = cm._part_get(*key)
    if hit is None:
        with cm._long_call(420, tokens):
            hit = cm._retrying(lambda: cm.ask_text(guide, content, tokens=tokens), tries=3, waits=(10, 30))
        cm._part_put(hit, *key)
    return hit


def repair(direction, sheet: Sheet, parts: dict[str, str], names: list[str], problem: str, image: Path | None = None) -> dict[str, str]:
    """Small edits to the named elements for a stated problem (a build error, a sheet they can be seen on, a wish of the person)."""
    wanted = set(names)
    text = (_film(direction, sheet) + "\n\nTHE ELEMENTS:\n" + "\n".join(_spec(e) for e in sheet.elements if e.name in wanted)
            + "\n\nYOUR CODE:\n" + "\n\n".join(parts[n] for n in names if n in parts) + (f"\n\n{problem}" if problem else ""))
    missing = [n for n in names if n not in parts]
    if missing:
        text += "\n\nNOT WRITTEN YET, write them in full: " + ", ".join(missing)
    content = text if image is None else [{"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(image.read_bytes()).decode()}},
                                          {"type": "text", "text": text}]
    return apply_edits(parts, _ask(DRAW + "\n\n" + LOOK, content, 12000), wanted)[0]


def _group(direction, sheet: Sheet, group: list[Element], folder: Path, note) -> dict[str, str]:
    names = [e.name for e in group]
    label = "، ".join(names)
    note(f"دارم این المان‌ها را می‌کشم: {label}")
    drawn = split(_ask(DRAW, _film(direction, sheet) + "\n\nDRAW THESE ELEMENTS:\n" + "\n".join(_spec(e) for e in group), 5000 + 5500 * len(group)))
    parts = {k: v for k, v in drawn.items() if k in names}
    image, error = None, ""
    for attempt in range(3):                                  # until it builds: a build error is repaired with small edits
        missing = [n for n in names if n not in parts]
        if not missing:
            try:
                image = render_sheet(direction, sheet, parts, folder / f"look{attempt}")
                break
            except RuntimeError as exc:
                error = str(exc)
                if server_fault(error):
                    raise
        if attempt == 2:
            raise RuntimeError(f"elements {label} do not build: {error[:300] or 'missing ' + ', '.join(missing)}")
        note(f"ساخت المان‌های {label} خطا داد؛ همان چند خط را اصلاح می‌کنم")
        parts = repair(direction, sheet, parts, names, "IT DOES NOT BUILD (there is no image); fix this error:\n" + error[:1200] if error else "")
    note(f"دارم عکس المان‌های {label} را می‌بینم و ایرادها را اصلاح می‌کنم")
    better = repair(direction, sheet, parts, names, "", image)
    if better != parts:
        try:
            render_sheet(direction, sheet, better, folder / "fixed")
            parts = better
        except RuntimeError as exc:
            log.warning("element correction does not build, the first drawing is kept: %s", str(exc)[:200])
    return parts


def server_fault(error: str) -> bool:
    """A failure of the server, not of the drawing: never sent to the model."""
    return _cm().infrastructure_failure(error) or "ERR_MODULE_NOT_FOUND" in error or "ENOSPC" in error or "ENOENT" in error


def draw(direction, sheet: Sheet, folder: Path, note=lambda text: None) -> dict[str, str]:
    jobs = [sheet.elements[i:i + PER_CALL] for i in range(0, len(sheet.elements), PER_CALL)]
    with ThreadPoolExecutor(max_workers=2) as pool:
        done = list(pool.map(lambda pair: _group(direction, sheet, pair[1], folder / f"g{pair[0]}", note), enumerate(jobs)))
    merged = {k: v for part in done for k, v in part.items()}
    return {e.name: merged[e.name] for e in sheet.elements if e.name in merged}
