"""Motion graphics from a chat message: the model writes the scenes, the platform assembles a correct page around them.

The model returns the *parts* of a clip (scene markup, CSS, the body of ``build(tl)`` and an optional ``update(t)``). The
document itself (HyperFrames root, sizes, duration, fonts, GSAP, the kit, timeline registration) is assembled here, so none
of the contract can be got wrong. Every part is validated before anything is rendered, and a rejection is fed back to the model.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
from html import escape
from html.parser import HTMLParser
from pathlib import Path
from functools import lru_cache
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from . import llm, speech
from .native_motion import NativeMotion
from .shotcraft_native import ShotcraftNative, NativeSpec, TextColumnNative, CardFlipNative, BeforeAfterNative, CardStackNative, parse_spec, ShotcraftMount, required_seconds as shotcraft_min_seconds
from .schemas import CreativeUnavailable

log = logging.getLogger(__name__)

DESIGNER_ROUTE = "motion_graphic_designer"
REPAIR_ROUTE = "motion_graphic_repair"

ROOT = Path(__file__).resolve().parents[1]
KIT = Path(__file__).resolve().parent / "motion_kit"       # inside the code layer: /app/presets is a host mount on the server
FORMATS = {"vertical": (1080, 1920), "horizontal": (1920, 1080), "square": (1080, 1080)}
MIN_SECONDS, MAX_SECONDS = 4.0, 90.0
MAX_PAGE_SCENES = 12          # a long script needs more scenes than the usual six; the plan's own cap (plan_cap) decides how many a brief gets
LIMITS = {"scenes_html": 40_000, "css": 24_000, "build_js": 20_000, "update_js": 8_000}
COMPOSITION_ID = "main"


class MotionPage(BaseModel):
    model_config = ConfigDict(extra="ignore")
    questions: list[str] = Field(default_factory=list)       # asked INSTEAD of a page when essential facts are missing
    title: str = ""
    summary: str = ""                                          # what the clip shows, one or two sentences, in the user's language
    format: Literal["vertical", "horizontal", "square"] = "vertical"
    duration: float = 15.0
    direction: Literal["rtl", "ltr"] = "rtl"                   # reading direction of the copy: Persian is rtl, English is ltr
    scenes_html: str = ""
    css: str = ""
    build_js: str = ""
    update_js: str = ""
    audio: list[dict] = Field(default_factory=list)            # narration clips: {"path": local file, "start": seconds, "duration": seconds}
    resource_receipts: list[dict] = Field(default_factory=list)
    native_components: list[dict] = Field(default_factory=list)
    shotcraft_components: list[ShotcraftMount] = Field(default_factory=list)
    image_clips: list[dict] = Field(default_factory=list)       # picture scenes: {"instance", "source", "start", "duration"}; copied to assets/ by write_project

    @field_validator("questions")
    @classmethod
    def _few(cls, value):
        return [str(q).strip() for q in value if str(q).strip()][:3]

    @property
    def size(self) -> tuple[int, int]:
        return FORMATS[self.format]

    def asks(self) -> bool:
        return bool(self.questions) and not self.scenes_html.strip()

    def public(self) -> dict:
        return {"title": self.title, "summary": self.summary, "format": self.format, "duration": self.duration,
                "width": self.size[0], "height": self.size[1], "resource_receipts": self.resource_receipts}


# ── validation ───────────────────────────────────────────────────────────────

_FORBIDDEN_TAGS = {"script", "style", "link", "iframe", "object", "embed", "form", "input", "button", "textarea", "select", "video", "audio",
                   "base", "meta", "br", "image", "foreignobject", "source", "track", "html", "head", "body"}
_FORBIDDEN_JS = (
    (r"\bMath\.random\b", "Math.random (use HM.random(seed))"), (r"\bDate\b", "Date"), (r"\bperformance\b", "performance"),
    (r"\bsetTimeout\b|\bsetInterval\b", "timers"), (r"\brequestAnimationFrame\b", "requestAnimationFrame"),
    (r"\bfetch\b|\bXMLHttpRequest\b|\bWebSocket\b|\bEventSource\b|\bsendBeacon\b", "network access"),
    (r"\bimport\b|\brequire\b|\beval\b|\bFunction\s*\(", "dynamic code or imports"), (r"\bdocument\.write\b", "document.write"),
    (r"\blocalStorage\b|\bsessionStorage\b|\bindexedDB\b|\bcookie\b", "storage"), (r"\bwebgl2?\b|\bTHREE\b", "WebGL"),
    (r"\brepeat\s*:\s*-1\b", "infinite repeat"), (r"\bgsap\s*\.", "gsap.* (add tweens to tl instead)"),
    (r"\bwindow\b|\bglobalThis\b", "window/globalThis"), (r"\.split\(\s*(?:\"\"|'')\s*\)", "splitting text into letters"),
    (r"\binnerHTML\b|\binsertAdjacentHTML\b|\bouterHTML\b", "injecting markup from JS (write it in scenes_html)"),
    (r"\bvw\b|\bvh\b|innerWidth|innerHeight", "viewport units"),
    (r"\.style\s*\.\s*stroke|\.style\s*\.\s*setProperty\s*\(\s*[\"']stroke", "setting stroke styles by hand (draw SVG lines with HM.draw, or tl.fromTo(path, {strokeDashoffset: len}, {strokeDashoffset: 0}))"),
    (r"(?:querySelectorAll|getElementsBy\w+)\s*\([^)]*\)\s*\.style\b", "a list of elements has no .style (loop over it or hand the selector to tl/HM)"),
)
_FORBIDDEN_CSS = (
    (r"@import", "@import"), (r"@keyframes", "@keyframes"), (r"\banimation(?:-[a-z-]+)?\s*:", "CSS animation"),
    (r"\btransition(?:-[a-z-]+)?\s*:", "CSS transition"), (r"position\s*:\s*fixed", "position:fixed"),
    (r"url\(\s*['\"]?(?!#|data:image/svg)", "url() other than #fragment or inline SVG"), (r"expression\(|behavior\s*:", "legacy script hooks"),
    (r"-?\d+(?:\.\d+)?\s*(?:vw|vh|vmin|vmax)\b", "viewport units (use pixels inside the stage)"),
    (r"font-family\s*:[^;}]*", None),
)
_FONTS = {"ray", "vazir", "kharazmi", "inter"}


class _Scan(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.problems: list[str] = []
        self.ids: list[str] = []
        self.scenes: list[str] = []
        self.depth = 0
        self.text: list[str] = []

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag in _FORBIDDEN_TAGS:
            self.problems.append(f"<{tag}> is not allowed in scenes_html")
        a = {k.lower(): (v or "") for k, v in attrs}
        from .ui_images import SRC as _PICTURE
        if tag == "img" and not _PICTURE.match(a.get("src", "")):
            self.problems.append('<img> may only show an attached picture: src="./assets/ui-<16 hex>.png" exactly as listed')
        for name, value in a.items():
            if name.startswith("on"):
                self.problems.append(f"event attribute {name} is not allowed")
            if name in {"href", "src", "xlink:href"} and not (value.startswith("#") or value.startswith("data:image/svg") or (tag == "img" and _PICTURE.match(value))):
                self.problems.append(f"{name}=\"{value[:40]}\" points outside the page (only #fragments are allowed)")
            if name == "style" and re.search(r"url\(\s*['\"]?(?!#)|animation|transition|position\s*:\s*fixed|\d\s*(?:vw|vh)\b", value, re.I):
                self.problems.append("inline style uses a forbidden property (url/animation/transition/fixed/vw/vh)")
        if "id" in a:
            self.ids.append(a["id"])
        if tag == "section" and "hm-scene" in a.get("class", "").split():
            self.scenes.append(a.get("id", ""))

    def handle_data(self, data):
        if data.strip():
            self.text.append(data.strip())


def _strip_strings(code: str) -> str:
    code = re.sub(r"/\*.*?\*/|//[^\n]*", " ", code, flags=re.S)
    return re.sub(r"([\"'`])(?:\\.|(?!\1).)*\1", '""', code, flags=re.S)


_KIT_NAMES = frozenset(re.findall(r"\bHM\.(\w+)\s*=", (KIT / "kit.js").read_text(encoding="utf-8")))


@lru_cache(maxsize=1)
def _motion_kit_names() -> frozenset:
    """What `MotionKit` really exports (read from the vendored file the first time a scene uses it, not at start-up)."""
    text = (KIT / "motion-kit.js").read_text(encoding="utf-8")
    match = re.search(r"window\.MotionKit\s*=\s*\{([^}]*)\}", text)
    return frozenset(re.findall(r"\w+", match.group(1))) if match else frozenset()


@lru_cache(maxsize=1)
def _motion_kit_curves() -> frozenset:
    """Every curve name `MotionKit.curve()` knows: the named library plus `kit.<name>` for its own curves."""
    text = (KIT / "motion-kit.js").read_text(encoding="utf-8")
    own = re.search(r"const C = \{(.*?)\n  \};", text, re.S)
    names = {f"kit.{k}" for k in re.findall(r"^\s+(\w+):\s*bez\(", own.group(1), re.M)} if own else set()
    lib = re.search(r"const LIB = \{(.*?)\n  \};", text, re.S)
    names |= set(re.findall(r"'([A-Za-z0-9]+(?:\.[A-Za-z0-9]+)+)'\s*:", lib.group(1))) if lib else set()
    return frozenset(names)


def unknown_motion_curves(code: str) -> list[str]:
    """Curve names written as strings that the library does not have ("kit.pop"): the page would die with `MotionKit: no curve "kit.pop"`."""
    if "curve" not in code:
        return []
    known = _motion_kit_curves()
    return sorted({name for name in re.findall(r"\bcurve\(\s*(?:'([^']*)'|\"([^\"]*)\")", re.sub(r"/\*.*?\*/|//[^\n]*", " ", code, flags=re.S)) for name in name if name and name not in known})


def unknown_motion_kit(code: str) -> list[str]:
    """MotionKit.<name> calls the library does not define (the page would die with "MotionKit.x is not a function")."""
    if "MotionKit" not in code:
        return []
    return sorted({name for name in re.findall(r"\bMotionKit\.(\w+)", _strip_strings(code)) if name not in _motion_kit_names()})


def unknown_helpers(code: str) -> list[str]:
    """HM.<name> calls that the kit does not define: the page would die with "HM.x is not a function" in the browser."""
    return sorted({name for name in re.findall(r"\bHM\.(\w+)", _strip_strings(code)) if name not in _KIT_NAMES})


def js_syntax_error(code: str) -> str:
    """The parser's complaint about ``code`` as a function body ("" when it parses or node is unavailable): the browser check would only report it
    as an opaque lint failure after the whole scene was already built."""
    if not code.strip():
        return ""
    probe = 'let s=require("fs").readFileSync(0,"utf8");try{new Function("tl","HM","t","T","D",s)}catch(e){console.log(e.message);process.exit(1)}'
    try:
        done = subprocess.run(["node", "-e", probe], input=code, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return ""
    return done.stdout.strip()[:200] if done.returncode == 1 else ""


_LAYOUT_TWEEN = re.compile(r"\btl\s*\.\s*(?:to|from|fromTo)\s*\([^;]*?\b(left|right|top|bottom|margin\w*|fontSize|letterSpacing|roundProps)\s*:", re.S)


def validate_page(page: MotionPage, *, min_scenes: int = 1) -> list[str]:
    """Human-readable problems (empty list = ready to assemble). They are sent back to the model verbatim."""
    problems: list[str] = []
    if not MIN_SECONDS <= page.duration <= MAX_SECONDS:
        problems.append(f"duration must be between {MIN_SECONDS:g} and {MAX_SECONDS:g} seconds (got {page.duration:g})")
    scenes_n = page.scenes_html.count('class="hm-scene')
    scale = min(3.0, max(1.0, scenes_n / 4))                  # the limits are sized for about four scenes; a reel of six or eight designed scenes needs proportionally more
    for name, limit in LIMITS.items():
        limit = int(limit * scale)
        if len(getattr(page, name)) > limit:
            problems.append(f"{name} is too long ({len(getattr(page, name))} > {limit} characters): simplify")
    if not page.scenes_html.strip():
        return problems + ["scenes_html is empty"]
    if not page.build_js.strip():
        problems.append("build_js is empty: add every animation to tl")
    scan = _Scan()
    scan.feed(page.scenes_html)
    problems += list(dict.fromkeys(scan.problems))
    if not scan.scenes:
        problems.append('scenes_html must contain <section class="hm-scene" id="..."> layers (one per scene)')
    if len(scan.scenes) != len(set(scan.scenes)) or "" in scan.scenes:
        problems.append("every scene needs its own unique id")
    if len(scan.ids) != len(set(scan.ids)):
        problems.append("duplicate element ids: " + ", ".join(sorted({i for i in scan.ids if scan.ids.count(i) > 1})[:5]))
    if not min_scenes <= len(scan.scenes) <= MAX_PAGE_SCENES:
        problems.append(f"use 2-6 scenes (got {len(scan.scenes)})")
    css = re.sub(r"/\*.*?\*/", " ", page.css, flags=re.S)
    for pattern, label in _FORBIDDEN_CSS:
        for match in re.finditer(pattern, css, re.I):
            if label is None:
                families = {f.strip(" '\"").lower() for f in match.group(0).split(":", 1)[1].split(",")}
                from . import font_catalog
                allowed = font_catalog.allowed_families() | _FONTS
                other = sorted(f for f in families if f and f not in allowed and f not in {"sans-serif", "serif", "monospace", "inherit"})
                if other:
                    problems.append("fonts other than the studio's font library are not available: " + ", ".join(other[:3]))
            else:
                problems.append(f"CSS: {label} is not allowed")
                break
    sizes = [float(m.group(1)) for m in re.finditer(r"font-size\s*:\s*(\d+(?:\.\d+)?)px", css, re.I)]
    sizes += [float(m.group(1)) for m in re.finditer(r"font\s*:\s*(?:[a-z]+\s+)?\d{3}\s+(\d+(?:\.\d+)?)px", css, re.I)]
    floor = 36 if page.size[0] >= 1080 else 28
    small = sorted({int(x) for x in sizes if x < floor})
    if small:
        problems.append(f"text of {', '.join(str(x) + 'px' for x in small[:4])} is unreadable on a phone: every text must be at least {floor}px (body 44px+, headlines 110px+)")
    for field in ("build_js", "update_js"):
        code = _strip_strings(getattr(page, field))
        for pattern, label in _FORBIDDEN_JS:
            if re.search(pattern, code):
                problems.append(f"{field}: {label} is not allowed")
    for field in ("build_js", "update_js"):
        missing = unknown_helpers(getattr(page, field))
        if missing:
            problems.append(f"{field}: HM.{', HM.'.join(missing)} does not exist. HM has only: " + ", ".join(sorted(n for n in _KIT_NAMES if not n.startswith("_") and n not in {"width", "height", "duration", "colors"})) + " (anything else: use tl.* with a selector)")
        wrong_curves = unknown_motion_curves(getattr(page, field))
        if wrong_curves:
            problems.append(f"{field}: no curve named {', '.join(repr(c) for c in wrong_curves)}. Use one of: " + ", ".join(sorted(_motion_kit_curves())))
        missing_kit = unknown_motion_kit(getattr(page, field))
        if missing_kit:
            problems.append(f"{field}: MotionKit.{', MotionKit.'.join(missing_kit)} does not exist. MotionKit has only: " + ", ".join(sorted(_motion_kit_names())))
        broken = js_syntax_error(getattr(page, field))
        if broken:
            problems.append(f"{field} has a JavaScript syntax error ({broken}): check brackets, quotes and commas, and write plain valid JS" + (" (T, D and tl already exist in build_js: never declare them; rename your own variable, e.g. const tt = ...)" if re.search(r"Identifier '(?:T|D|tl)' has already", str(broken)) else ""))
    for found in _LAYOUT_TWEEN.finditer(_strip_strings(page.build_js)):
        problems.append(f"build_js tweens the layout property '{found.group(1)}': animate x/y/scale/opacity instead (left/top/margin/fontSize/letterSpacing stutter in the renderer and fail its check)")
        break
    if re.search(r"</?\s*script", page.build_js + page.update_js, re.I):
        problems.append("do not include <script> tags in build_js/update_js: they are function bodies")
    if not re.search(r"\btl\s*\.|\bHM\s*\.", _strip_strings(page.build_js)):
        problems.append("build_js never adds an animation (use tl.fromTo/tl.to or HM.rise/HM.fadeUp ...)")
    visible_text = " ".join(scan.text)
    if len(visible_text) < 6 and not (page.native_components or page.shotcraft_components):
        problems.append("the scenes carry almost no text: write the copy inside the scenes")
    return list(dict.fromkeys(problems))


# ── assembly ─────────────────────────────────────────────────────────────────

_LTR_CSS = (
    "@font-face{font-family:Inter;src:url('./assets/fonts/inter.ttf');font-weight:100 900;font-style:normal}\n"
    "#root{direction:ltr;font-family:Inter,Ray,sans-serif}\n"
    ".hm-scene{direction:ltr;text-align:left}")


def direction_of(texts) -> str:
    """ltr when the spoken copy is English, rtl for Persian (the studio default)."""
    from brain.localize import language_of
    return "ltr" if language_of(" ".join(str(t) for t in texts)) == "en" else "rtl"


def _fonts_css() -> str:
    from engine.hyperframes.scenes import fonts_css
    return fonts_css()


from . import font_catalog, skills_library


def assemble(page: MotionPage) -> str:
    """The complete HyperFrames page. The only file the renderer opens."""
    width, height = page.size
    duration = round(page.duration, 3)
    update = page.update_js.strip()
    update_block = (
        f"const __update = function (t) {{\n{update}\n}};\n"
        f"const __clock = {{ t: 0 }};\n"
        f"tl.to(__clock, {{ t: {duration}, duration: {duration}, ease: 'none', onUpdate() {{ __update(__clock.t); }} }}, 0);\n"
        f"__update(0);\n" if update else ""
    )
    def _tag(i, clip):
        role = clip.get("role")
        name = role if role in {"music", "master"} else f"vo{i}"
        suffix = Path(str(clip["path"])).suffix.lstrip(".") or "wav"
        return (f'<audio id="{name}" src="assets/{name}.{suffix}" data-start="{float(clip["start"]):g}" '
                f'data-duration="{float(clip["duration"]):g}" data-track-index="{3 if role == "music" else 1}"></audio>')
    audio_tags = "\n".join(_tag(i, clip) for i, clip in enumerate(page.audio, 1))
    scene_html = page.scenes_html
    seen = set()
    for raw in page.shotcraft_components:
        mount = ShotcraftMount.model_validate(raw.model_dump())
        if not mount.asset or not mount.asset.startswith("assets/"+mount.instance+"-") or mount.format != page.format or mount.start+mount.duration > page.duration+.05 or mount.instance in seen:
            raise ValueError("Native Shotcraft mount does not match its owned artifact and timeline")
        seen.add(mount.instance)
        slot = f'<div id="{mount.instance}-slot"></div>'
        if scene_html.count(slot) != 1:
            raise ValueError("Native Shotcraft requires exactly one owned scene slot")
        video = (f'<video id="{mount.instance}-video" class="clip" src="{mount.asset}" '
                 f'data-start="{mount.start:g}" data-duration="{mount.duration:g}" data-track-index="2" muted playsinline '
                 'style="position:absolute;inset:0;width:100%;height:100%;object-fit:contain"></video>')
        scene_html = scene_html.replace(slot,video)
    return f"""<!doctype html>
<html lang="{"en" if page.direction == "ltr" else "fa"}"{' dir="ltr"' if page.direction == "ltr" else ""}>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width={width}, height={height}">
<title>{escape(page.title or 'Motion graphic')}</title>
<script src="./assets/gsap.min.js"></script>
<script src="./assets/kit.js"></script>
<script src="./assets/motion-kit.js"></script>
<style>
{_fonts_css()}{font_catalog.faces_css(font_catalog.used_families(page.css, page.scenes_html))}
{(KIT / 'kit.css').read_text()}
{_LTR_CSS if page.direction == "ltr" else ""}
{page.css}
</style>
</head>
<body>
<div id="root" data-composition-id="{COMPOSITION_ID}" data-start="0" data-width="{width}" data-height="{height}" data-duration="{duration}">
<div id="stage">
{scene_html}
</div>
{audio_tags}
</div>
<script>
const tl = gsap.timeline({{ paused: true }});
HM._bind(tl, {{ duration: {duration}, width: {width}, height: {height} }});
(function build(tl) {{
{page.build_js}
}})(tl);
{update_block}window.__timelines["{COMPOSITION_ID}"] = tl;
</script>
</body>
</html>
"""


def write_project(directory: Path, page: MotionPage, *, on_component_progress=None) -> Path:
    """index.html + local assets (GSAP, the kit, fonts). No network is needed at render time."""
    from engine.hyperframes.assets import ensure_gsap
    from engine.hyperframes.scenes import FONT_FILES
    assets = directory / "assets"
    (assets / "fonts").mkdir(parents=True, exist_ok=True)
    shutil.copy2(ensure_gsap(), assets / "gsap.min.js")
    shutil.copy2(KIT / "kit.js", assets / "kit.js")
    shutil.copy2(KIT / "motion-kit.js", assets / "motion-kit.js")
    for target, source in FONT_FILES.items():
        shutil.copy2(ROOT / "presets" / "fonts" / source, assets / "fonts" / target)
    font_catalog.copy_assets(assets / "fonts", font_catalog.used_families(page.css, page.scenes_html))
    inter = ROOT / "presets" / "fonts" / "Inter.ttf"
    if page.direction == "ltr" and inter.is_file():
        shutil.copy2(inter, assets / "fonts" / "inter.ttf")
    for i, clip in enumerate(page.audio, 1):
        source = Path(str(clip["path"]))
        if source.is_file():
            shutil.copy2(source, assets / f"{clip['role'] if clip.get('role') in ('music', 'master') else f'vo{i}'}{source.suffix or '.wav'}")
    for clip in page.image_clips:
        source = Path(str(clip["source"]))
        if not source.is_file():
            raise ValueError("a picture scene's drawing video is missing: " + source.name)
        shutil.copy2(source, assets / f"{clip['instance']}.mp4")
    if page.native_components:
        from .native_motion import materialize
        receipts = [materialize(directory, NativeMotion.model_validate(e["spec"]), e["instance"], e["duration"])
                    for e in page.native_components]
        page.resource_receipts = [r for r in page.resource_receipts if r.get("integration") != "vendored-code-execution"] + receipts
    if page.shotcraft_components:
        from .shotcraft_native import materialize as materialize_shotcraft
        from .native_video_checks import inspect_native_frames,inspect_card_regions
        mounts, receipts = [], []
        for mount in page.shotcraft_components:
            if mount.format != page.format or mount.start+mount.duration > page.duration+.05:
                raise ValueError("Native component does not match the owned page timeline")
            callback = (lambda percent, instance=mount.instance: on_component_progress(instance,percent)) if on_component_progress else None
            record = materialize_shotcraft(directory,mount.spec,mount.instance,mount.duration,mount.format,on_progress=callback)
            record = {**record,"frame_audit":inspect_native_frames(directory/record["asset"],
                dark_background=isinstance(mount.spec,(TextColumnNative,CardFlipNative)),height=round(288*page.size[1]/page.size[0]),
                expected_frames=round(mount.duration*30))}
            if isinstance(mount.spec,CardFlipNative):
                record["card_region_audit"]=inspect_card_regions(directory/record["asset"],mount.spec,round(mount.duration*30))
            mounts.append(mount.model_copy(update={"asset":record["asset"]}))
            receipts.append(record)
        page.shotcraft_components = mounts
        page.resource_receipts = [r for r in page.resource_receipts if r.get("integration") != "native-shotcraft-code"] + receipts
    (directory / "index.html").write_text(assemble(page), encoding="utf-8")
    (directory / "page.json").write_text(page.model_dump_json(indent=1), encoding="utf-8")
    return directory / "index.html"


# ── authoring ────────────────────────────────────────────────────────────────

GUIDE = """You are a senior motion designer for a Persian-first video studio. A person describes a short motion graphic in chat; you design it.
It is rendered frame by frame in a headless browser at 30 fps, so you will never see it: build it correct by construction and make it look
designed by a professional: specific to this content, layered, alive, with ONE memorable signature idea. Never a slideshow of fades.

Return ONE JSON object and nothing else:
{"questions": [], "title": "...", "summary": "...", "format": "vertical|horizontal|square", "duration": 15,
 "scenes_html": "...", "css": "...", "build_js": "...", "update_js": ""}

WHEN TO ASK: only if the request lacks something you cannot responsibly invent: the topic itself, or hard facts the clip must state (names,
prices, dates, numbers, links, offers). Then return {"questions": ["..."]} (at most 3, short, in the user's language) and leave the rest empty.
If the person answers that you should decide ("خودت انتخاب کن", "هر چی خودت صلاح می‌دونی"), do not ask again: use short generic wording and
placeholders without any invented number, price, date, address or name of a real thing. If the request gives a topic and you can write honest copy from it, do NOT ask: decide and design. Never invent statistics, prices, dates,
testimonials or claims. Use only facts in the request or in the page content provided. Defaults: vertical 1080x1920, 15-20 s.

THE PARTS
- format/duration: vertical 1080x1920 (default), horizontal 1920x1080 or square 1080x1080; 4-30 seconds. End on a held final frame (1.5 s+).
- scenes_html: 2-6 full-frame layers, in order: <section class="hm-scene" id="s1">...</section>. Later layers sit on top. The first is visible from
  the start; reveal the others with HM.wipe or your own tween. Position everything absolutely in PIXELS inside the frame (never vw/vh/%-of-window).
  Unique ids everywhere. Inline SVG for any drawing (icons, charts, diagrams, logos you invent); no <video>, <br>, <script>, <style>, forms; <img> only for an ATTACHED PICTURE listed in the facts, with its exact src.
- css: plain CSS for your markup. Fonts: ONLY the families named in the FONTS OF THIS FILM block of the request (use extreme weight contrast
  between title and body); "Ray" (300-900) is the safe fallback. Do not set transform in CSS on anything you animate; no
  @keyframes, animation, transition, @import, position:fixed, remote url().
- build_js: the BODY of function build(tl). Add EVERY animation to the paused timeline with an absolute start time as the last argument, for
  example tl.from("#title", {opacity: 0, y: 60, duration: .7}, 1.2) or HM.rise(".t1", 1.2). Do not use gsap.* directly, timers, Date,
  Math.random, window, fetch. Anything that appears later must start hidden through its own entrance tween.
- update_js (optional): the BODY of function update(t) for per-frame effects that depend only on t: typing, counters, streaming words,
  progress bars, particles from HM.random(seed). Idempotent: it may be called for any t, in any order.

KIT (global HM; build helpers add to the timeline at the given time in seconds)
- HM.rise(targets, at, {stagger, duration}) slides text up from a mask. Markup: <span class="hm-mask"><span class="hm-rise">text</span></span>;
  target the .hm-rise. HM.sink(targets, at) exits upward.
- HM.fadeUp(targets, at, {y, stagger, duration}), HM.fadeOut(targets, at), HM.pop(targets, at, {from}) scale-in with overshoot,
  HM.slide(targets, at, {x, dir:"right"|"left"}).
- HM.wipe(scene, at, {kind, x, y, band, duration}) reveals a .hm-scene (kind: diamond, iris, slice, rise or fade; the assembler already adds one entrance per scene and varies the kind, so you rarely need it) from (x, y) (default: centre); band is a colour that
  leads the edge; it also hides the scenes it covers. If you reveal a scene by your own tween, call HM.hide(earlierScene, at) once covered.
  HM.draw(svgPaths, at, {duration, stagger}) strokes SVG paths drawing themselves (give them stroke, fill none). Never write el.style.strokeDasharray
  or any .style by hand: the element may not exist yet and the page crashes; tween with tl/HM and a selector string instead.
- HM.set(targets, vars, at) jumps to a state at a time (HM.set(".a", {opacity: 0}, 0)). These are ALL the HM helpers; never call another one.
- HM.words(element) wraps whole words in spans for HM.stream. Call it in build_js.
- In update_js: HM.type(el, text, start, charsPerSecond, t); HM.stream(spans, start, wordsPerSecond, t); HM.counter(el, value, start, duration, t,
  {prefix, suffix, decimals, persian}); HM.progress(barEl, percent, start, duration, t); HM.fa(n) Persian digits; HM.clamp, HM.easeOut(p),
  HM.random(seed) -> function returning 0..1.
- HM.width, HM.height are the frame size.

PERSIAN TYPOGRAPHY (breaking these breaks the text)
- Write the copy in Persian unless the person wrote in another language. Whole-word or whole-line animation only: never split a word into
  letters, never animate letters individually (it breaks the joining). Use the half-space (نیم‌فاصله) correctly and Persian digits.
- dir is rtl and text is right-aligned; wrap Latin names, URLs and numbers-with-units in dir="ltr" elements.
- Line-height at least 1.35 for Persian. Leave room: a headline of N words in a 900 px column needs about N x 110 px at 120 px type.

DESIGN
- USE THE WHOLE FRAME: spread content over the safe area ABOVE the caption band (vertical: y 220-1290; y 1320-1640 belongs to the narration captions, keep every element, line, floor and figure out of it); never leave the middle or the sides empty. Fewer, larger
  elements beat many small ones. No text under 36 px anywhere (labels 40 px+, body 44 px+).
- Hook: something moves in the first 0.5 s and the subject is clear by 2 s. One idea per scene, 3-6 s each, few words, very large type
  (headlines 110-300 px, body at least 44 px on a 1080-wide frame). Vertical: keep key content between y=220 and y=1540 (apps cover the edges).
- Pick a palette of 3-5 colours from the subject, tint neutrals toward the accent, make the accent vivid. One repeated motion device (a shape,
  a transition, a type treatment); keep everything else quiet. Backgrounds are never flat: a gradient, shape, grain (SVG feTurbulence) or grid.
- Easing: power3.out entrances, power3.in exits, 0.5-0.9 s per move, staggers 0.06-0.15 s. Start the next scene's entrance before the previous ends.
  Use contrast between scale, weight and colour for hierarchy. Text must stay inside the frame and clear of other text.
- No GPU: keep blur, backdrop-filter and large shadows few and small.
- Text must keep readable contrast (WCAG large text 3:1+) against whatever is behind it at every moment, and nothing may overlap other text.
- Do not add branding for any company that is not the subject of the request.
"""

EXAMPLE = {
    "questions": [], "title": "کافه نارنج", "summary": "کلیپ ۱۰ ثانیه‌ای معرفی کافه با سه صحنه.", "format": "vertical", "duration": 10,
    "scenes_html": ('<section class="hm-scene" id="s1"><p class="lede"><span class="hm-mask"><span class="hm-rise">هر صبح، تازه برشته</span></span></p></section>'
                    '<section class="hm-scene" id="s2"><p class="big" id="beans">۰</p><p class="label"><span class="hm-mask"><span class="hm-rise">نوع دانه از شش کشور</span></span></p></section>'
                    '<section class="hm-scene" id="s3"><p class="cta"><span class="hm-mask"><span class="hm-rise">کافه نارنج</span></span></p></section>'),
    "css": ("#stage{background:#12332B;color:#FDF7F3}#s2{background:#FDF7F3;color:#12332B}#s3{background:#E8772E}"
            ".lede{position:absolute;top:760px;right:90px;left:90px;margin:0;font:900 150px/1.35 Ray}"
            ".big{position:absolute;top:520px;right:90px;left:90px;margin:0;font:900 300px/1.1 Ray;color:#B8470F}"
            ".label{position:absolute;top:900px;right:90px;left:90px;margin:0;font:800 64px/1.4 Ray}"
            ".cta{position:absolute;top:760px;right:60px;left:60px;margin:0;text-align:center;font:900 140px/1.3 Ray;color:#12332B}"),
    "build_js": ('HM.rise("#s1 .hm-rise", 0.2);\nHM.wipe("#s2", 3.2, {band: "#E8772E"});\nHM.fadeUp("#beans", 3.8);\nHM.rise("#s2 .hm-rise", 4.1);\n'
                 'HM.wipe("#s3", 6.8, {band: "#12332B", y: 1400});\nHM.rise("#s3 .hm-rise", 7.4);'),
    "update_js": 'HM.counter("#beans", 6, 3.8, 1.2, t);',
}


def build_request(brief: str, *, context: str = "", previous: MotionPage | None = None, change: str = "", brand: str = "", style: str = "") -> str:
    parts = [f"REQUEST:\n{brief.strip()}"]
    if style:
        parts.append(f"REFERENCE STYLE (keep following it):\n{style.strip()[:7000]}")
    if brand:
        parts.append(f"BRAND (use only when the request is about this brand):\n{brand.strip()}")
    if context:
        parts.append(f"PAGE CONTENT the person linked (the only source of facts besides the request):\n{context.strip()[:6000]}")
    if previous is not None:
        parts.append("CURRENT VERSION (apply the change to this and return the COMPLETE new object; keep everything not mentioned):\n"
                     + json.dumps(previous.model_dump(exclude={"questions"}), ensure_ascii=False))
        parts.append(f"CHANGE REQUESTED:\n{change.strip()}")
    parts.append("EXAMPLE of the exact shape (content invented only to show the kit):\n" + json.dumps(EXAMPLE, ensure_ascii=False))
    return "\n\n".join(parts)


def author(brief: str, *, context: str = "", previous: MotionPage | None = None, change: str = "", brand: str = "", style: str = "",
           used: list[str] | None = None, repairs: int = 2) -> MotionPage:
    """One validated page (or the questions to ask first). Rejections are fed back to the model."""
    request = build_request(brief, context=context, previous=previous, change=change, brand=brand, style=style)
    problems: list[str] = []
    for attempt in range(repairs + 1):
        user = request if not problems else request + "\n\nYour previous answer was rejected. Fix EVERY point and return the complete JSON object again:\n- " + "\n- ".join(problems[:10])
        route = DESIGNER_ROUTE if attempt == 0 else REPAIR_ROUTE
        page = llm.ask(MotionPage, GUIDE, user, route=route, tokens=12000, attempts=2, used=used)
        if page.asks():
            return page
        page.build_js, page.update_js = repair_js(page.build_js, page.duration), repair_js(page.update_js, page.duration)
        problems = validate_page(page)
        if not problems:
            return page
        log.warning("motion graphic rejected (attempt %d): %s", attempt + 1, problems[:3])
    raise CreativeUnavailable("motion graphic did not pass validation: " + "; ".join(problems[:3]))


def repair(page: MotionPage, failure: str, *, brief: str = "", used: list[str] | None = None) -> MotionPage:
    """A page that passed static validation but failed the browser checks or the render: ask for a corrected full page."""
    request = build_request(brief or page.title, previous=page, change="The renderer rejected this page. Fix exactly what it reports and change nothing else:\n" + failure[:1800])
    corrected = llm.ask(MotionPage, GUIDE, request, route=REPAIR_ROUTE, tokens=12000, attempts=2, used=used)
    corrected.build_js, corrected.update_js = repair_js(corrected.build_js, corrected.duration), repair_js(corrected.update_js, corrected.duration)
    problems = validate_page(corrected)
    if corrected.asks() or problems:
        raise CreativeUnavailable("the corrected page did not pass validation: " + "; ".join(problems[:3] or ["it asked a question"]))
    return corrected


# ── planned authoring: a plan first, then every scene on its own (in parallel) ───────────────────────────────────

_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


class Palette(BaseModel):
    model_config = ConfigDict(extra="ignore")
    bg: str = "#0F172A"
    surface: str = "#1E293B"
    ink: str = "#F8FAFC"
    accent: str = "#F59E0B"
    accent2: str = "#38BDF8"

    @field_validator("bg", "surface", "ink", "accent", "accent2")
    @classmethod
    def _hex(cls, value):
        text = str(value).strip()
        if not _HEX.match(text):
            raise ValueError("colours must be #RRGGBB")
        return text


class ScenePlan(BaseModel):
    model_config = ConfigDict(extra="ignore")
    headline: str                      # the exact on-screen copy of the scene's main line
    idea: str                          # what happens visually, in one or two sentences (the user's language)
    start: float
    end: float
    narration: str = ""                # the line spoken while the scene is on screen (Persian, as it is read aloud)
    shotcraft_id: str = ""
    native_component: NativeMotion | None = None
    shotcraft_component: NativeSpec | None = None
    transition: str = ""               # how this scene enters (a key of ENTRANCE_LIBRARY); empty or unknown = chosen from the film's style
    visual: str = "code"                               # "code" = a designed page (default) or "image" = a generated picture drawn on screen stroke by stroke (creative/image_scene.py)
    visual_why: str = ""                               # one short sentence: why this scene is a picture / code
    visual_priority: int = 3                           # 1-5: how much this scene deserves a picture when the budget is short (hook and climax high)
    image_prompt: str = ""                             # English: what the picture shows (no style words, no text), for visual == "image"
    cues: list[dict] = Field(default_factory=list)     # {"word", "t"}: when each spoken word is heard, in seconds from this scene's start (from the real voice take)
    beats: list[float] = Field(default_factory=list)   # the music's strong beats that fall inside this scene, in seconds from its start (empty without synced music)
    accent: float | None = None                        # the music's drop / accent inside this scene, in seconds from its start
    beat_s: float = 0.0                                # seconds between two beats of the music

    @field_validator("visual", mode="before")
    @classmethod
    def _visual(cls, value):
        return "image" if str(value or "").strip().lower() == "image" else "code"

    @field_validator("visual_priority", mode="before")
    @classmethod
    def _priority(cls, value):
        try:
            return min(5, max(1, int(value)))
        except (TypeError, ValueError):
            return 3

    @model_validator(mode="after")
    def one_native_source(self):
        if self.native_component and self.shotcraft_component:
            raise ValueError("Choose one native component per scene, not competing render sources")
        return self

    @field_validator("shotcraft_id")
    @classmethod
    def _known_shot(cls, value):
        from .shotcraft import catalog
        if value and value not in {row["id"] for row in catalog()}:
            raise ValueError("Use an exact Shotcraft resource ID from the supplied catalog")
        return value


class MotionPlan(BaseModel):
    model_config = ConfigDict(extra="ignore")
    questions: list[str] = Field(default_factory=list)
    title: str = ""
    summary: str = ""
    format: Literal["vertical", "horizontal", "square"] = "vertical"
    duration: float = 15.0
    palette: Palette = Field(default_factory=Palette)
    signature: str = ""                # the one memorable device that repeats through the clip
    title_font: str = ""               # a font-library id (headlines, big numbers); empty = the studio default
    body_font: str = ""                # a font-library id (labels, callouts, small text)
    font_why: str = ""                 # one sentence: what in the letter shapes fits this film
    caption_style: str = ""            # how the narration is typeset on screen: plate|marker|bar|pop|outline|minimal (creative/captions.py); empty = chosen from the film's title
    skills: list[str] = Field(default_factory=list)   # up to two craft-skill ids (creative/skills_library.py) the scene designers read for this film
    design_direction: str = Field(default="", max_length=2500)
    image_style: str = ""              # English: ONE style sentence prefixed to every picture prompt of the film (line weight, colours, ground), so all pictures look alike
    scenes: list[ScenePlan] = Field(default_factory=list)

    @classmethod
    def clean_llm_data(cls, data):
        """A model asked for a catalogue id or component parameters sometimes invents them (0 of 96 scenes were ever right in the studio's films, and one invented id used to
        reject the whole plan twice over). The optional part is dropped, the scene stays a custom design. Only a model's raw answer goes through this (llm._ask): saved plans and
        ScenePlan itself stay strict."""
        if not isinstance(data, dict) or not isinstance(data.get("scenes"), list):
            return data
        from .shotcraft import catalog
        known = {row["id"] for row in catalog()}
        scenes = []
        for raw in data["scenes"]:
            if isinstance(raw, dict):
                raw = dict(raw)
                if raw.get("shotcraft_id") and raw["shotcraft_id"] not in known:
                    raw["shotcraft_id"] = ""
                for key, model in (("native_component", NativeMotion), ("shotcraft_component", NativeSpec)):
                    if raw.get(key) is not None:
                        try:
                            model.model_validate(raw[key])
                        except Exception:
                            raw[key] = None
                if raw.get("native_component") and raw.get("shotcraft_component"):
                    raw["shotcraft_component"] = None
            scenes.append(raw)
        return {**data, "scenes": scenes}

    @field_validator("questions")
    @classmethod
    def _few(cls, value):
        return [str(q).strip() for q in value if str(q).strip()][:3]

    @field_validator("skills", mode="before")
    @classmethod
    def _skills(cls, value):
        from . import skills_library
        return skills_library.normalize_ids(value if isinstance(value, list) else [])

    def asks(self) -> bool:
        return bool(self.questions) and not self.scenes


class SceneDraft(BaseModel):
    model_config = ConfigDict(extra="ignore")
    timebase: Literal["absolute", "local"] = "absolute"  # old saved drafts retain their timing
    html: str
    css: str = ""
    build_js: str
    update_js: str = ""
    native_component: NativeMotion | None = None
    shotcraft_component: NativeSpec | None = None
    image_clip: dict | None = None     # a picture scene: {"instance", "source" (the drawing video), "picture", "prompt"}; mounted as a clip by assemble_scenes


PLAN_GUIDE = """You are the creative director of a Persian-first motion-graphics studio. A person describes a short clip in chat. Plan it so that
scene designers can build each scene on their own. Return ONE JSON object and nothing else:
{"questions": [], "title": "...", "summary": "...", "format": "vertical|horizontal|square", "duration": 15,
 "palette": {"bg": "#RRGGBB", "surface": "#RRGGBB", "ink": "#RRGGBB", "accent": "#RRGGBB", "accent2": "#RRGGBB"},
 "signature": "...", "title_font": "<font id>", "body_font": "<font id>", "font_why": "...", "caption_style": "plate|marker|bar|pop|outline|minimal", "skills": [], "image_style": "...", "scenes": [{"headline": "...", "narration": "...", "idea": "...", "start": 0, "end": 4, "visual": "code|image", "visual_why": "...", "visual_priority": 3, "image_prompt": "..."}]}

WHEN TO ASK: only if the request lacks something you cannot responsibly invent: the topic itself, or hard facts the clip must state (names, prices,
dates, numbers, links, offers). Then return {"questions": ["..."]} (at most 3, short, in the user's language) and nothing else. If the person answers that
you should decide, use short generic wording and placeholders without any invented number, price, date, address or name of a real thing. If the
request gives a topic and you can write honest copy from it, do NOT ask. When the request says the clip is about the SAME TOPIC as a reference video («همین موضوع», "the same subject") and a REFERENCE SPEECH transcript and/or REFERENCE CONTENT block is supplied, THAT is the topic (the speech first, the frame texts second; read ALL of it, not only the opening): work out the subject from it AND KEEP ITS THESIS AND STRUCTURE (the claim it makes and the stages/steps/points it lists, in its order; state the thesis in `summary`; do not generalise it into advice of your own), make every scene serve that subject (not the visual metaphor of the reference's first seconds), write the clip on that subject in your own words (state the subject you understood in `summary`), and do NOT ask what the topic is. Ask only if the block is empty or says nothing about a subject. Never invent statistics, prices, dates, testimonials or claims: use only facts
in the request or in the page content provided. Defaults: vertical, 15-20 seconds.
VISUAL ENGINE (decide for EVERY scene: "code" = a page designed with SVG and motion; "image" = one generated picture drawn on screen stroke by stroke; a picture costs 2-3 times a code scene, so choose it only where it earns that):
- "code" for: numbers, charts, comparisons, lists, timelines, cards and interface mockups, text-led scenes, anything that must show exact Persian text, scenes shorter than 3 s, repeated structures. DEFAULT.
- "image" for: figurative illustration (people, rooms, objects, a character, a metaphor, an emotional moment) and the film's hook or peak when it is figurative. A reference that is itself illustrated (drawn people and places, not diagrams) points to pictures for its figurative beats; a reference made of diagrams, numbers or type points to code.
- At most about 40 % of the scenes may be "image" (the studio drops the lowest visual_priority ones beyond that). visual_priority 1-5: hook and peak 5, ordinary figurative 3.
- For an "image" scene write image_prompt in ENGLISH: only what the picture SHOWS (subjects, composition, one idea); never colours or line style (image_style carries them), never any text or numbers in the picture. Words are typeset by the studio, never drawn.
- image_style: ONE English sentence for the whole film (line weight, colours, ground, density, lighting), for example "Minimal line illustration on a pure black background, thin glowing white lines only, soft light bloom, lots of empty space, flat pictogram style". Pictures need a DARK ground; when the palette is light, use code. Empty when no scene is an image.
CAPTION_STYLE (how the spoken narration is typeset on screen, one choice for the whole film, set in the film's body font): plate = rounded card (calm, corporate, soft); marker = highlighter bar that follows the spoken word (educational, explainer); bar = full-width editorial lower third with an accent rule (news, serious, data); pop = one huge word at a time in the title font (viral, energetic, short punchy lines); outline = bold outlined words without a box (story, social, busy backgrounds); minimal = small light text with a progress line (luxury, quiet, poster-like). Pick the one that fits this film's tone and design; never leave it empty. Use plate only for a calm, corporate or soft film; a poster-like, editorial, story or energetic film should use marker, bar, pop or outline.

PLAN
- 2-6 scenes that tile the whole duration without gaps (the first starts at 0, each starts where the previous ends, the last ends at duration), each
  at least 2.5 s; the last scene holds still for 1.5 s+ (name, call to action). 4-90 seconds in total.
- headline: the exact Persian words shown as that scene's main line (short: 2-7 words; whole words only). idea: what moves and how, concretely
  (a counter climbing, a diagram drawing itself, cards stacking...), specific to this content and different from the neighbours.
- palette: 3-5 colours chosen from the subject; ink must read clearly on bg (contrast 4.5:1+), accent must be vivid. signature: ONE memorable
  device that repeats (a shape, a transition, a type treatment). title: 2-5 words. summary: one or two sentences describing the clip, user's language.
- When PAGE CONTENT is provided, build the scenes from its real facts: use its exact names, platforms, benefits, numbers, offers and address, quoted as
  written; never replace them with generic claims. Leave out what the page does not state.
- Do not add branding for any company that is not the subject of the request.
- narration: the sentence a human narrator speaks over that scene, in natural spoken Persian (conversational, complete sentences, no list syntax). The clip is
  voiced: one or two sentences per scene, about 2.6 spoken words per second of the scene's length minus half a second. It must not repeat the headline word
  for word: the headline is the short on-screen punch, the narration is the explanation. The first scene's narration is the hook. Up to 90 seconds in total;
  20-40 seconds is typical when the request carries a script.
- When the request contains an approved script (scene lines with "متن روی صفحه" and "روایت"), keep its on-screen text and narration exactly as written.
- A SUPPLIED NARRATION SCRIPT in the request is final: use its lines exactly, one scene per line, and never regenerate it. With no script supplied, write the narration yourself. If a supplied script really needs improvement, ask in `questions` and wait; do not edit it.
- ATTACHED PICTURES listed in the facts are already provided (a screenshot of any shape): never ask the person to upload one, and plan the scenes that should show it.
- Include design_direction: one shared visual system for the whole film (grid, typography hierarchy, framing, illustration/material language,
  whitespace, foreground/background relationship, motion energy and a reason for the transition). Palette alone is not a design system.
- transition (scenes 2+): how the scene enters, chosen by what the cut means and the film's editing style, never in turn. One of: @ENTRANCES@. Calm, premium films use fade/blur/zoom and rarely more than one hard cut;
  energetic films use slice/shutter/push. Do not repeat the same transition twice in a row and do not use diamond more than once.
- Each scene may include shotcraft_id from the supplied catalog. Select the recipe by its explanatory meaning, not its name or visual noise.
  Vary the visual mechanism across scenes; do not choose data charts unless verified numerical facts are supplied. Use the supplied source reference
  as a design recipe, not an executable Remotion tool. Do not promise unsupported runtime capabilities.
"""

_SCENE_INTRO = """You are a senior motion designer. You build ONE scene of a clip that a creative director planned; other designers build the other scenes at
the same time, so stay inside your scene. It is rendered frame by frame in a headless browser (you never see it): build it correct by construction and make
it look designed by a professional. Return ONE JSON object and nothing else:
{"html": "...", "css": "...", "build_js": "...", "update_js": ""}

THE CONTRACT
- html: the INNER markup of your scene (the platform wraps it in <section class="hm-scene" id="sN"> that already has the palette background and ink colour).
  Position everything absolutely in PIXELS inside the frame. Every id you create must start with "sN-". Inline SVG for any drawing; <img> only for an ATTACHED PICTURE listed in the facts (its exact src); no <video>,
  <br>, <script>, <style>, forms, remote URLs.
- css: plain CSS for your markup. EVERY selector must start with #sN (for example `#sN .hero{...}`). Fonts: ONLY the families named in FONTS OF THIS FILM (below). No transform on elements you animate, no @keyframes, animation, transition, @import, position:fixed, remote url(). No text under 36 px.
- build_js: the BODY of build(tl). The scene is on screen from time T to T+D (given below; T and D are also defined as numeric variables in your code, so T + 0.4 works; NEVER tween left/top/right/bottom/margin*/fontSize/letterSpacing (animate x, y, scale, rotation, opacity or clipPath instead; set layout once in CSS). NEVER declare const/let/var named T, D or tl: they already exist and redeclaring them is a syntax error, so give your own values other names); its entrance transition (varied per scene) is added by the
  platform, so start your content tweens at T+0.15 or later, using ABSOLUTE times (T + offset) as the last argument, and finish them by T+D-0.3. Use
  tl.fromTo/tl.from/tl.to/tl.set or the HM helpers; never gsap.* directly, timers, Date, Math.random, window, fetch. Anything that appears later must start
  hidden through its own entrance tween.
- update_js (optional): the BODY of update(t) for per-frame effects that depend only on t (counters, typing, streaming words, bars).
- Use the whole frame above the caption band (y 220-1290): the scene must look complete at every moment from T+1 s on. Nothing of the scene inside y 1320-1640 (the narration captions sit there). No overlapping text.
"""


def _between(text: str, start: str, end: str) -> str:
    return text[text.index(start):text.index(end)]


SCENE_GUIDE = (_SCENE_INTRO + "\n" + _between(GUIDE, "KIT (global HM", "DESIGN") + "\n" + _between(GUIDE, "DESIGN", "- Do not add branding").replace("\n- Hook:", "\n- (Hook, applies to the clip) ", 1))


WORDS_PER_SECOND = 1.8                      # spoken Persian narration with its pauses (measured: 110-116 words filled 60-65 s of films)
_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
_SECONDS = re.compile(r"(\d{1,3}(?:[.,٫]\d)?)\s*(?:-|–|تا|to)?\s*(\d{1,3})?\s*(?:ثانیه|ثانيه|sec(?:ond)?s?\b|s\b)", re.I)
_MINUTES = re.compile(r"(\d{1,2})\s*(?:دقیقه|دقيقه|min(?:ute)?s?\b)", re.I)


def requested_seconds(brief: str) -> float | None:
    """The length the person asked for ("حدود ۴۵ ثانیه", "45 seconds", "یک دقیقه"), or None. A range takes its middle; anything outside the film limits is ignored."""
    text = str(brief or "").translate(_DIGITS).replace("٫", ".").replace(",", ".").replace("\u200c", " ")      # «یک‌دقیقه‌ای» is written with a half-space
    found = None
    if re.search(r"یک\s*دقیقه|one minute", text, re.I):
        found = 60.0
    match = _MINUTES.search(text)
    if match:
        found = float(match.group(1)) * 60
    match = next((m for m in _SECONDS.finditer(text) if not re.search(r"(?:\bدر|\bظرف|\bwithin|\bin|\bunder|\bfor)\s*$", text[max(0, m.start() - 12):m.start()], re.I)), None)
    if match:                                     # "ساخته می‌شود در ۳۰ ثانیه" is a claim about a product, not the length of the film
        low = float(match.group(1))
        high = float(match.group(2)) if match.group(2) else low
        if high >= low:
            found = (low + high) / 2
    return found if found and MIN_SECONDS <= found <= MAX_SECONDS else None


def length_problems(plan: "MotionPlan", seconds: float | None) -> list[str]:
    """A film is within 15 % of the length that was asked for; the reason names the scenes' words so the planner can cut or add."""
    if not seconds:
        return []
    low, high = seconds * 0.85, seconds * 1.15
    if low <= plan.duration <= high:
        return []
    words = sum(len(scene.narration.split()) for scene in plan.scenes)
    spoken = speech.total_seconds([scene.narration for scene in plan.scenes]) * speech.MARGIN
    target_words = int(words * (seconds / spoken)) if spoken > 0 and words else int(seconds * WORDS_PER_SECOND)
    return [f"the person asked for about {seconds:g} seconds but the plan lasts {plan.duration:g} s with {words} narration words (spoken, they take about {spoken:.0f} s): make the whole film "
            f"{low:.0f}-{high:.0f} s with about {target_words} narration words in total, fewer or shorter scenes if needed"]


class _Narration(llm.BaseModel):
    lines: list[str]


def retime_to(plan: "MotionPlan", seconds: float) -> "MotionPlan":
    """Re-tile the scenes so the film lasts `seconds`: each scene keeps at least the time its narration needs, the rest is shared in proportion
    (a deterministic repair; when the words alone need more than `seconds`, the scenes keep what the words need)."""
    needs = [max(2.0, speech.speech_seconds(s.narration) * speech.MARGIN + 0.9) if s.narration.strip() else 2.5 for s in plan.scenes]
    total = sum(needs)
    spare = max(0.0, seconds - total)
    scale = (total + spare) / total if total else 1.0
    cursor, scenes = 0.0, []
    for scene, need in zip(plan.scenes, needs):
        length = round(need * scale, 2)
        scenes.append(scene.model_copy(update={"start": round(cursor, 2), "end": round(cursor + length, 2)}))
        cursor += length
    return plan.model_copy(update={"scenes": scenes, "duration": round(cursor, 2)})


def fit_length(plan: "MotionPlan", seconds: float, language: str = "fa") -> "MotionPlan | None":
    """The plan's narration rewritten to the length that was asked for: one small model call that only shortens (or lengthens) each scene's line to
    a word target, then the scenes are re-tiled. Facts and order are kept; None when the model's answer is unusable (the caller regenerates)."""
    count = len(plan.scenes)
    words = [len(s.narration.split()) for s in plan.scenes]
    spoken = speech.total_seconds([s.narration for s in plan.scenes]) * speech.MARGIN
    total = sum(words)
    if not total or not spoken:
        return None
    ratio = seconds / spoken
    targets = [max(3, round(w * ratio)) for w in words]
    rows = "\n".join(f"{i + 1}. [{w} words -> about {t} words] {s.narration}" for i, (s, w, t) in enumerate(zip(plan.scenes, words, targets)))
    system = ("You edit the narration lines of a short video. Rewrite each numbered line to the word target given for it (+-1 word), keeping its meaning, its facts and its order; "
              "never add a claim, a number or a name that is not already in the lines. Keep the language and tone of each line. "
              f"Return JSON {{\"lines\": [...]}} with exactly {count} strings, in order, without numbers or brackets.")
    try:
        got = llm.ask(_Narration, system, f"{'Persian' if language == 'fa' else 'English'} narration, the whole film must be spoken in about {seconds:g} seconds.\n{rows}",
                      route=PLAN_ROUTE, tokens=1500, attempts=2)
    except Exception as exc:
        log.warning("narration length fit failed: %s", str(exc)[:160])
        return None
    lines = getattr(got, "lines", None)
    if not isinstance(lines, list) or len(lines) != count or any(not str(line).strip() for line in lines):
        return None
    fitted = plan.model_copy(update={"scenes": [s.model_copy(update={"narration": str(line).strip()}) for s, line in zip(plan.scenes, lines)]})
    return retime_to(fitted, seconds)


def validate_plan(plan: MotionPlan, *, max_scenes: int = 6) -> list[str]:
    problems: list[str] = []
    if not MIN_SECONDS <= plan.duration <= MAX_SECONDS:
        problems.append(f"duration must be between {MIN_SECONDS:g} and {MAX_SECONDS:g} seconds")
    if not 2 <= len(plan.scenes) <= max_scenes:
        problems.append(f"plan 2-{max_scenes} scenes (got {len(plan.scenes)})")
        return problems
    cursor = 0.0
    for index, scene in enumerate(plan.scenes, 1):
        if isinstance(scene.shotcraft_component,(TextColumnNative,CardFlipNative,BeforeAfterNative,CardStackNative)) and plan.format!="horizontal":
            problems.append(f"scene {index}: {scene.shotcraft_component.resource_id} requires horizontal format")
        if scene.shotcraft_component and not shotcraft_min_seconds(scene.shotcraft_component) <= scene.end-scene.start <= 12:
            problems.append(f"scene {index}: native Shotcraft requires {shotcraft_min_seconds(scene.shotcraft_component):g}–12 seconds for this caption and its reading hold")
        if scene.shotcraft_component and scene.shotcraft_component.caption != scene.headline.strip():
            problems.append(f"scene {index}: native Shotcraft caption must match the approved headline exactly")
        if scene.native_component:
            from .native_motion import SUPPORTED, content_problems
            if scene.native_component.resource_id not in SUPPORTED:
                problems.append(f"scene {index}: component adapter has not passed its browser gate")
            problems.extend(f"scene {index}: {problem}" for problem in content_problems(scene.native_component, scene.end-scene.start))
            if scene.native_component.resource_id == "hyperframes:notes-typing":
                p = scene.native_component.parameters
                required = max(10, len(str(p.get("lines", ""))) * .2 / max(.5, float(p.get("speed", 1))) + 2)
                if scene.end-scene.start < required:
                    problems.append(f"scene {index}: notes-typing needs at least {required:g} seconds for its explicit text; do not cut its typing short")
        if scene.native_component and plan.format != "vertical":
            problems.append(f"scene {index}: native component is currently verified for vertical format only")
        if abs(scene.start - cursor) > 0.15:
            problems.append(f"scene {index} must start at {cursor:g} (the previous scene's end), not {scene.start:g}")
        if scene.end - scene.start < 2.4:
            problems.append(f"scene {index} is shorter than 2.5 seconds")
        if not scene.headline.strip():
            problems.append(f"scene {index} has no headline")
        if not scene.narration.strip():
            problems.append(f"scene {index} has no narration (every scene is voiced)")
        else:
            need = speech.speech_seconds(scene.narration) * speech.MARGIN
            if need > (scene.end - scene.start) - 0.4:
                problems.append(f"scene {index}: the narration needs about {need:.1f} s but the scene lasts {scene.end - scene.start:.1f} s: shorten the narration or lengthen the scene")
        cursor = scene.end
    if abs(cursor - plan.duration) > 0.3:
        problems.append(f"the last scene must end at the duration ({plan.duration:g}), not {cursor:g}")
    return problems


_LOOK_KEYS = ("typography:", "composition:", "motion language:", "transitions:", "visual density:", "overall feel:", "measured palette:")


def reference_look(style: str, limit: int = 1500) -> str:
    """The visual lines of a reference-style block (typography, composition, motion, density, feel, measured palette), without the speech transcript that opens it."""
    lines = [line.strip() for line in (style or "").splitlines() if line.strip().lower().startswith(_LOOK_KEYS)]
    return "\n".join(lines)[:limit]


def reference_hexes(style: str) -> list[str]:
    found = re.search(r"measured palette:\s*([^\n]+)", style or "", re.I)
    return re.findall(r"#[0-9a-fA-F]{6}", found.group(1)) if found else []


def _chroma(code: str) -> int:
    r, g, b = (int(code[i:i + 2], 16) for i in (1, 3, 5))
    return max(r, g, b) - min(r, g, b)


def reference_is_achromatic(style: str) -> bool:
    """True when every colour measured in the reference is (nearly) a grey: a black-and-white line drawing. Dark compression noise (a faint green or blue cast) does not count as a colour."""
    colours = reference_hexes(style)
    return bool(colours) and all(_chroma(code) <= 48 for code in colours)


def fit_palette(plan_: "MotionPlan", style: str) -> "MotionPlan":
    """A film made 'like this reference' wears the reference's colours: for a grey reference the palette becomes black, white and greys whatever the planner chose."""
    if not reference_is_achromatic(style):
        return plan_
    greys = sorted(code for code in reference_hexes(style) if _chroma(code) <= 12) or sorted(reference_hexes(style))
    bg = greys[0] if greys else "#0A0A0A"
    surface = greys[1] if len(greys) > 1 else "#1C1C1C"
    palette = plan_.palette.model_copy(update={"bg": bg, "surface": surface, "ink": "#E8E8E8", "accent": "#FFFFFF", "accent2": "#8C8C8C"})
    return plan_.model_copy(update={"palette": palette})


FIDELITY = (
    "REFERENCE FIDELITY: the person asked for a film that LOOKS like the reference below, so its look OVERRIDES every default of the DESIGN rules above wherever they disagree "
    "(vivid accent, never-flat backgrounds, huge headlines, whole-frame filling, cards and plates). Match: (1) COLOUR: use only the measured palette; when it is greys, the film is "
    "black/white/grey only, with no teal, blue or any other hue; (2) TYPE SCALE: text as small and light as the reference's (a short line of 44-72 px, regular weight), not a big title; "
    "(3) PICTURE LANGUAGE: the same kind of drawing (thin-line pictograms and diagrams drawn with HM.draw, flat black ground, much empty space) instead of cards, boxes, gradients or panels; "
    "(4) MOTION: lines draw themselves, figures and labels enter one after another on their spoken words, something is always moving in every 1-2 seconds of the scene. "
    "CAPTIONS: choose caption_style to match the reference's own subtitles (small, dim, no box: minimal). "
    "The narration is already typeset by the caption layer at the bottom: never write narration sentences on screen and keep every element out of the caption band. "
    "Draw the REAL subject of the scene (people, a room, a table, a head, a phone, a filmstrip) as line pictograms; never a generic placeholder such as a picture-frame icon with a mountain and a sun, an empty rectangle or a box with a title."
)


def add_motion_floor(draft, n: int, duration: float, minimum: int = 8):
    """A valid scene with too few animation calls gets an entrance for every element that has none, spread over the scene, so no scene sits still."""
    moves = len(re.findall(r"\b(?:tl|HM)\s*\.", draft.build_js)) + len(re.findall(r"\bHM\.", draft.update_js))
    if moves >= minimum:
        return draft
    ids = list(dict.fromkeys(re.findall(r'\bid="(s%d-[\w-]+)"' % n, draft.html)))
    used = draft.build_js + "\n" + draft.update_js
    free = [i for i in ids if i not in used and not i.endswith(("-bg", "-stage"))]
    if not free:
        return draft
    span = max(0.8, duration * 0.65)
    step = min(0.55, span / max(1, len(free)))
    lines = [f'tl.from("#{i}", {{opacity: 0, y: 34, duration: 0.7, ease: "power3.out"}}, {round(0.25 + k * step, 2)});' for k, i in enumerate(free[:14])]
    return draft.model_copy(update={"build_js": draft.build_js.rstrip() + "\n" + "\n".join(lines)})


_LIKE_REFERENCE = re.compile(r"همین|همان|مثل|شبیه|دقیق|عین|same|exactly|like (?:this|the)", re.I)


def reference_seconds(brief: str, style: str) -> float | None:
    """When the person asks for a film 'like this reference' and the reference is 15-90 s long, the film is about as long as the reference (it has that many beats to cover)."""
    found = re.search(r"\b\d+ shots? in (\d+(?:\.\d+)?)s", style or "")
    if not found or not _LIKE_REFERENCE.search(brief or ""):
        return None
    seconds = float(found.group(1))
    return seconds if 15 <= seconds <= 90 else None


def plan_request(brief: str, *, context: str = "", brand: str = "", style: str = "", fonts: str = "") -> str:
    from .shotcraft import catalog
    parts = [f"REQUEST:\n{brief.strip()}", "AVAILABLE SHOTCRAFT REFERENCES (choose exact IDs for suitable scenes):\n" + json.dumps(catalog(), ensure_ascii=False,separators=(",",":"))]
    from .native_motion import catalog as native_catalog, CATALOG_CONTRACT
    from .shotcraft_native import catalog as shotcraft_native_catalog
    rows=native_catalog()
    # Lossless shared metadata: don't repeat the same policy in all 45 entries.
    from collections import Counter
    shared={key:rows[0][key] for key in ("avoid_when",) if all(row[key]==rows[0][key] for row in rows)}
    shared['minimum_seconds']=Counter(row['minimum_seconds'] for row in rows).most_common(1)[0][0]
    compact_rows=[{key:value for key,value in row.items() if (key not in shared or value!=shared[key]) and value!=[]} for row in rows]
    # Intern identical parameter definitions without dropping bounds/descriptions.
    compact_rows=json.loads(json.dumps(compact_rows))
    repeated=Counter(json.dumps(v,sort_keys=True,ensure_ascii=False,separators=(',',':')) for row in compact_rows for v in row['inputs']['parameters'].values())
    refs={value:'p'+str(i) for i,(value,count) in enumerate((v,n) for v,n in repeated.items() if n>1 and len(v)>60)}
    definitions={key:json.loads(value) for value,key in refs.items()}
    for row in compact_rows:
        for key,value in row['inputs']['parameters'].items():
            ref=refs.get(json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',',':')))
            if ref:row['inputs']['parameters'][key]={'$ref':ref}
    parts.append("EXECUTABLE COMPONENTS (optional native_component on a scene; original pinned code executes, NOT model-authored JS):\n" + CATALOG_CONTRACT + "\n" + json.dumps({"shared_metadata":shared,"parameter_definitions":definitions,"entries":compact_rows}, ensure_ascii=False, separators=(",", ":"))
                 + "\nUse only for the stated role and vertical format. Keep explanatory scenes custom; do not turn the entire video into titles. Omit native_component when unsuitable. Native text must match the approved headline; never add facts.")
    parts.append('Resolve parameter $ref names from parameter_definitions; shared_metadata supplies missing entry fields. All required_content fields remain mandatory.')
    parts.append("NATIVE SHOTCRAFT (shotcraft_component executes original code; shotcraft_id alone remains reference-guided authoring):\n" + json.dumps(shotcraft_native_catalog(),ensure_ascii=False,separators=(",",":"))
                 + "\nWhen a native design fits the actual meaning and constraints, use its typed shotcraft_component, not a model recreation of its code. Keep custom scene design when no native component fits. Never claim that shotcraft_id authoring executed original TSX.")
    parts.append("Card-flip is a brief three-feature overview. Reading holds are per-card, NOT a guarantee of serial reading of all three cards; keep copy terse or use sequential custom scenes for detailed explanation.")
    from . import skills_library
    if skills_library.planning_block(brief):
        parts.append(skills_library.planning_block(brief))
    parts.append(font_catalog.planning_block() + (f"\nVISION ADVICE (a model looked at the specimens of every font and recommends): {fonts}" if fonts else ""))
    if style:
        parts.append(f"REFERENCE STYLE (observed in the reference video the person gave: follow its rhythm, type treatment, colour feel, transitions and density; never copy its words; its REFERENCE CONTENT, when listed, tells the subject):\n{style.strip()[:7000]}\n\n{FIDELITY}")
    if brand:
        parts.append(f"BRAND (use only when the request is about this brand):\n{brand.strip()}")
    if context:
        parts.append(f"PAGE CONTENT the person linked (the only source of facts besides the request):\n{context.strip()[:6000]}")
    return "\n\n".join(parts)


PLAN_ROUTE = "motion_graphic_planner"


def apply_handoff(plan: MotionPlan, brief: str) -> MotionPlan:
    """An approved script (from Instagram GPT) fixes the scenes: their on-screen text, narration and picture notes are used exactly; the planner keeps the
    palette, the signature device and the title. Times follow the idea's own seconds (the narration is measured and the scenes retimed afterwards)."""
    from . import handoff
    data = handoff.parse(brief)
    if not data:
        return plan
    cursor, scenes = 0.0, []
    if len(data["lines"]) > 8:
        raise CreativeUnavailable("این سناریو بیش از ۸ صحنه دارد؛ برای حفظ همهٔ صحنه‌ها آن را به چند ویدیو تقسیم کنید.")
    for line in data["lines"]:
        length = max(2.6, float(line["seconds"]), speech.speech_seconds(line["say"]) * speech.MARGIN + 0.5)
        original = plan.scenes[len(scenes)] if len(scenes) < len(plan.scenes) else None
        scenes.append(ScenePlan(headline=line["title"].strip() or line["say"][:40], narration=line["say"].strip(), idea=(line["see"] or plan.summary).strip(),
                                start=round(cursor, 2), end=round(cursor + length, 2), shotcraft_id=original.shotcraft_id if original else "",
                                native_component=NativeMotion.model_validate({**original.native_component.model_dump(), "text": line["title"].strip() or line["say"][:40]})
                                if original and original.native_component else None,
                                shotcraft_component=parse_spec({**original.shotcraft_component.model_dump(),"caption":line["title"].strip() or line["say"][:40]})
                                if original and original.shotcraft_component else None))
        cursor += length
    if len(scenes) < 2:
        return plan
    if cursor > MAX_SECONDS:
        raise CreativeUnavailable("نریشن سناریوی تأییدشده از سقف مدت موشن طولانی‌تر است؛ متن را کوتاه یا به چند ویدیو تقسیم کنید. هیچ صحنه‌ای حذف نشد.")
    return plan.model_copy(update={"scenes": scenes, "duration": round(cursor, 2)})


def fit_scene_timing(plan: MotionPlan) -> MotionPlan:
    """Lengthen scenes whose narration cannot be spoken in time and re-tile the plan (a deterministic repair, never a cut of the words).

    Only used when the scenes already tile the plan; the total may grow up to MAX_SECONDS. Anything else is left for the validator."""
    scenes, cursor, changed = [], 0.0, False
    for scene in plan.scenes:
        length = scene.end - scene.start
        need = speech.speech_seconds(scene.narration) * speech.MARGIN + 0.5 if scene.narration.strip() else 0.0
        if need > length - 0.4:
            length, changed = need + 0.4, True
        scenes.append(scene.model_copy(update={"start": round(cursor, 2), "end": round(cursor + length, 2)}))
        cursor += length
    if not changed or cursor > MAX_SECONDS:
        return plan
    return plan.model_copy(update={"scenes": scenes, "duration": round(cursor, 2)})


_SAYS_ENGLISH = re.compile(r"english\s+(?:narration|voice|script|copy|text)|narration\s*\(?\s*english|(?:narrat\w+|voice\w*|written|speak\w*)\s+in\s+english|روایت\s+انگلیسی|به\s*انگلیسی", re.I)
_SAYS_PERSIAN = re.compile(r"persian\s+(?:narration|voice|script|copy|text)|(?:narrat\w+|voice\w*|written|speak\w*)\s+in\s+persian|به\s*فارسی|روایت\s+فارسی", re.I)


def film_language(brief: str) -> str:
    """The language the film is in: said outright, else the language most of the request is written in (a short Persian instruction
    in front of an English brief does not make the film Persian)."""
    from creative.audio.persian import is_persian
    english, persian = _SAYS_ENGLISH.search(brief or ""), _SAYS_PERSIAN.search(brief or "")
    if english and not persian: return "en"
    if persian and not english: return "fa"
    return "fa" if is_persian(brief or "") else "en"


def _is_dark(code: str) -> bool:
    try:
        r, g, b = (int(code[i:i + 2], 16) for i in (1, 3, 5))
    except (ValueError, IndexError):
        return True
    return (0.299 * r + 0.587 * g + 0.114 * b) < 90


def enforce_image_budget(plan_: MotionPlan, mode: str | None = None) -> MotionPlan:
    """The studio's budget rule for picture scenes: only scenes with a prompt, no ready-made components, a dark film, and at most the mode's share (highest priority first)."""
    from . import image_scene
    if not any(sc.visual == "image" for sc in plan_.scenes):
        return plan_
    mode = mode or os.environ.get("MOTION_IMAGE_BUDGET", "balanced")
    limit = image_scene.share_for(mode, len(plan_.scenes)) if image_scene.enabled() else 0
    if not _is_dark(plan_.palette.bg):
        limit = 0
    eligible = [i for i, sc in enumerate(plan_.scenes) if sc.visual == "image" and sc.image_prompt.strip() and not sc.native_component and not sc.shotcraft_component]
    keep = set(sorted(eligible, key=lambda i: (-plan_.scenes[i].visual_priority, i))[:limit])
    scenes = []
    for i, sc in enumerate(plan_.scenes):
        if sc.visual == "image" and i not in keep:
            sc = sc.model_copy(update={"visual": "code", "visual_why": (sc.visual_why + " " if sc.visual_why else "") + "(به‌دلیل بودجهٔ تصویر یا شرایط فیلم، با کد ساخته می‌شود)"})
        scenes.append(sc)
    return plan_.model_copy(update={"scenes": scenes})


def plan(brief: str, *, context: str = "", brand: str = "", style: str = "", used: list[str] | None = None, repairs: int = 2, fonts: str = "", advice: dict | None = None,
         image_mode: str | None = None) -> MotionPlan:
    return enforce_image_budget(_plan(brief, context=context, brand=brand, style=style, used=used, repairs=repairs, fonts=fonts, advice=advice), image_mode)


def _plan(brief: str, *, context: str = "", brand: str = "", style: str = "", used: list[str] | None = None, repairs: int = 2, fonts: str = "", advice: dict | None = None) -> MotionPlan:
    """The plan (or the questions to ask first). A plan that does not tile the duration is sent back with the reasons."""
    from . import handoff
    approved = handoff.parse(brief)
    # Reject unsupported handoffs before spending on planning. Apply the exact
    # approved words and speech-safe timing BEFORE judging a model's proposal.
    if approved:
        apply_handoff(MotionPlan(), brief)
    request = plan_request(brief, context=context, brand=brand, style=style, fonts=fonts)
    guide = PLAN_GUIDE
    if film_language(brief) == "en":
        guide = PLAN_GUIDE.replace("Persian-first", "English-language").replace("natural spoken Persian", "natural spoken English").replace("the exact Persian words", "the exact English words").replace("Persian", "English")
        request = ("LANGUAGE OF THE FILM: English. Write every headline, idea, narration, title and summary in English (never Persian), "
                   "whatever language the instructions around the brief are written in.\n\n") + request
    from . import script_given
    supplied = script_given.extract(brief)
    if supplied:
        request = (f"SUPPLIED NARRATION SCRIPT ({len(supplied)} lines): the person wrote it, so it is final. Make exactly {len(supplied)} scenes, one per line in order (the usual 2-6 scene limit does not apply to a supplied script, and you never ask to group lines); "
                   "each scene's narration is that line word for word. Never rewrite, shorten, extend, translate or add to it. If you believe the script has a real "
                   "problem, do not change it: ask one short question in `questions` instead.\n" + "\n".join(f"{i}. {line}" for i, line in enumerate(supplied, 1)) + "\n\n") + request
    if approved:
        request = ("APPROVED SCRIPT: the person already approved this idea in Instagram GPT, so do not ask any question. The numbered scene lines are final: "
                   "where the brief also holds a whole-narration text, a caption, a call to action or notes that differ from them, the scene lines win and the rest is context. "
                   "Never merge, drop or retime scenes to fit a rule; choose palette, device and title yourself.\n\n") + request
    cap = plan_cap(brief, len(supplied), bool(approved))
    if cap > 6 and not supplied and not approved:
        request += (f"\n\nTHIS BRIEF IS LONG ({len(brief.split())} words): use up to {cap} scenes, about one per 3-6 seconds of narration, so every scene's narration fits its length; "
                    "the usual 2-6 scene limit does not apply to it.")
    wanted_s = None if (supplied or approved) else requested_seconds(brief)
    if not wanted_s and not (supplied or approved):
        wanted_s = reference_seconds(brief, style)
    if wanted_s:
        request += (f"\n\nLENGTH: the person asked for about {wanted_s:g} seconds. The whole film must last {wanted_s * 0.85:.0f}-{wanted_s * 1.15:.0f} s: about {int(wanted_s * WORDS_PER_SECOND)} narration words "
                    f"in total (Persian is spoken at about {WORDS_PER_SECOND:g} words a second once pauses are counted), and scenes sized so that they tile exactly that. Do not exceed it. "
                    f"Plan about {max(3, round(wanted_s / 8))} scenes of 6-9 s with at most {max(8, int(wanted_s * WORDS_PER_SECOND / max(3, round(wanted_s / 8))) + 3)} narration words each; count the words before you answer.")
    problems: list[str] = []
    for attempt in range(repairs + 1):
        user = request if not problems else request + "\n\nYour previous plan was rejected. Fix EVERY point and return the complete JSON again:\n- " + "\n- ".join(problems)
        result = llm.ask(MotionPlan, guide, user, route=PLAN_ROUTE, tokens=3500, attempts=2, used=used)
        if result.asks() and not approved:          # an approved handoff has its scenes already; a question from the model is not a reason to stop
            return result
        if approved:
            result = apply_handoff(result, brief)
        if supplied and len(result.scenes) == len(supplied):
            result = script_given.apply(result, supplied)
        result = fix_fonts(result, advice)
        result = fit_palette(result, style)
        problems = validate_plan(result, max_scenes=cap)
        if not problems:
            problems = length_problems(result, wanted_s)
        if supplied and len(result.scenes) != len(supplied):
            problems.insert(0, f"the person's narration script has {len(supplied)} lines: make exactly {len(supplied)} scenes, one per line, narration word for word")
        if problems and all("the narration needs about" in item for item in problems):
            result = fit_scene_timing(result)
            problems = validate_plan(result, max_scenes=cap)
            if not problems:             # lengthening the scenes to fit too many words can take the film far past the length that was asked for
                problems = length_problems(result, wanted_s)
        if problems and wanted_s and all(item.startswith("the person asked for about") for item in problems):
            fitted = fit_length(result, wanted_s, film_language(brief))        # one small call that only edits the lines; far more reliable than another whole plan
            if fitted is not None:
                again = validate_plan(fitted, max_scenes=cap)
                if not again and not length_problems(fitted, wanted_s):
                    log.info("motion plan narration fitted to about %.0f s (was %.0f s)", wanted_s, result.duration)
                    return fitted
        if not problems:
            return result
        log.warning("motion plan rejected (attempt %d): %s", attempt + 1, problems[:3])
        if attempt == repairs and wanted_s and all(item.startswith("the person asked for about") for item in problems):
            log.warning("motion plan kept although it is %.0f s for a request of about %.0f s: only its length was off after every repair", result.duration, wanted_s)
            return result                      # a film a little off the asked length is better than no film
    raise CreativeUnavailable("motion plan did not pass validation: " + "; ".join(problems[:3]))


def fix_fonts(plan_: MotionPlan, advice: dict | None = None) -> MotionPlan:
    """The two fonts of a plan are always real library ids: the planner's own choice when valid, else the vision advice, else the studio default."""
    advice = advice or {}
    title = font_catalog.resolve(plan_.title_font, font_catalog.resolve(advice.get("title_font", ""), font_catalog.DEFAULT_TITLE))
    body = font_catalog.resolve(plan_.body_font, font_catalog.resolve(advice.get("body_font", ""), title if not (font_catalog.get(title) or {}).get("display_only") else font_catalog.DEFAULT_BODY))
    return plan_.model_copy(update={"title_font": title, "body_font": body, "font_why": plan_.font_why or str(advice.get("why") or "")})


def plan_cap(brief: str, supplied: int = 0, approved: bool = False) -> int:
    """How many scenes a plan may have: six for a short brief, more when the text to be voiced is long (a script's own line count is not a scene limit)."""
    cap = max(8, supplied) if supplied else 8 if approved else 6
    words = len(str(brief or "").split())
    if words >= 60:
        cap = max(cap, min(MAX_PAGE_SCENES, 6 + words // 20))
    return min(cap, MAX_PAGE_SCENES) if not supplied else cap


def scope_css(n: int, css: str) -> str:
    """Every rule of scene N is confined to #sN: a selector that forgets the prefix gets it (a deterministic repair, not another model call)."""
    prefix = f"#s{n}"

    def rule(match):
        parts = []
        for raw in match.group(1).split(","):
            selector = raw.strip()
            if not selector:
                continue
            parts.append(selector if selector.startswith(prefix) else f"{prefix} {selector}")
        return ",".join(parts) + "{" + match.group(2) + "}"

    return re.sub(r"([^{}]+)\{([^{}]*)\}", rule, re.sub(r"/\*.*?\*/", " ", css, flags=re.S))


def _scene_page(n: int, draft: SceneDraft, plan: MotionPlan) -> MotionPage:
    return MotionPage(title=plan.title, format=plan.format, duration=plan.duration,
                      scenes_html=f'<section class="hm-scene" id="s{n}">{draft.html}</section>', css=scope_css(n, draft.css),
                      build_js=draft.build_js, update_js=draft.update_js)


def music_block(scene: ScenePlan) -> str:
    """What the film's music does inside this scene, for its designer: the beat spacing, the strong beats and the accent, all on the scene's own clock. Empty without synced music."""
    if not scene.beats and scene.accent is None:
        return ""
    lines = ["MUSIC OF THIS FILM (the viewer hears it; times are seconds from the scene start, measured from the real track):"]
    if scene.beats:
        lines.append(f"- a beat every {scene.beat_s:g} s; strong beats at " + ", ".join(f"{b:g}" for b in scene.beats))
    if scene.accent is not None:
        lines.append(f"- the music's biggest accent (its drop) lands at {scene.accent:g} s: put the scene's strongest visual event (the reveal, the biggest move or number) exactly there")
    lines.append("Land entrances, scale pops, cuts inside the scene and text reveals ON these times (a tween that starts on a beat), but never at the cost of the narration cue times above, "
                 "which come first. Do not make every element hit every beat: pick the beats that carry meaning, leave the rest still.")
    return "\n".join(lines)


def scene_request(plan: MotionPlan, n: int, brief: str, context: str = "", style: str = "") -> str:
    scene = plan.scenes[n - 1]
    outline = [{"scene": i, "headline": sc.headline, "idea": sc.idea, "from": sc.start, "to": sc.end} for i, sc in enumerate(plan.scenes, 1)]
    parts = [f"YOU BUILD SCENE s{n} (N = {n}). LOCAL CLOCK: T = 0, D = {round(scene.end - scene.start, 2):g}. "
             "The assembler applies the global start ONCE. Never add a global offset. Every tween uses an explicit numeric LOCAL position from 0 to D; "
             "all tween durations, delays, repeats and staggers must finish before D. HM.pop from is a NUMBER, never a direction string. "
             "Keep the main content readable through the final frame; the assembler owns scene transitions.",
             f"THIS SCENE\nheadline (exact words, Persian): {scene.headline}\nidea: {scene.idea}"
             + (f"\nnarration spoken over this scene (the viewer HEARS it; the visuals must illustrate it and the on-screen text must support it, not duplicate it): {scene.narration}" if scene.narration else "")
             + (("\nSPOKEN WORD TIMES from the real voice take (seconds from the scene start): " + " ".join(f"{c['word']}@{c['t']:g}" for c in scene.cues[:70])
                 + "\nThe lower part of the frame (from about 69% of the height down to 85%) is reserved for the narration shown as typography; keep every other element out of it. "
                   "Plan the motion on these times: the entrance of each callout, label, number or picture lands on the word that names it, and the headline is complete when its word is spoken. "
                   "Do not spread entrances evenly or by guess.") if scene.cues else ""),
             font_catalog.designer_block(font_catalog.resolve(plan.title_font, font_catalog.DEFAULT_TITLE), font_catalog.resolve(plan.body_font, font_catalog.DEFAULT_BODY)),
             skills_library.designer_block(plan.skills),
             music_block(scene),
             f"THE WHOLE CLIP (for rhythm and coherence; do not build the other scenes)\ntitle: {plan.title}; format {plan.format} {FORMATS[plan.format][0]}x{FORMATS[plan.format][1]}; "
             f"{plan.duration:g} s; palette {plan.palette.model_dump_json()}; signature device: {plan.signature or 'none'}\n" + json.dumps(outline, ensure_ascii=False),
             f"ORIGINAL REQUEST:\n{brief.strip()[:1500]}"]
    if context:
        parts.append("FACTS you may use (the only ones besides the request):\n" + context.strip()[:5000])
    if style:
        look = reference_look(style)
        parts.append(FIDELITY + "\nTHE REFERENCE:\n" + (look or style.strip()[:900]))
    if plan.design_direction:
        parts.append("SHARED DESIGN BIBLE (all scenes must follow, not invent their own system):\n" + plan.design_direction)
    if scene.shotcraft_id:
        from .shotcraft import scene_reference
        parts.append(scene_reference(scene.shotcraft_id))
    parts.extend(_picture_rules(plan, n))
    parts.append("Palette background and ink are already applied to #s%d; use accent colours for emphasis." % n)
    return "\n\n".join(parts)


_PICTURE = re.compile(r"\./assets/[\w.-]+\.(?:png|jpe?g|webp)", re.I)


def _picture_rules(plan: MotionPlan, n: int) -> list[str]:
    """Rules for a scene that shows an attached picture: never covering the headline, and a different treatment each time the same picture comes back."""
    mine = set(_PICTURE.findall(plan.scenes[n - 1].idea))
    if not mine:
        return []
    rules = ["PICTURE FRAME: the picture's frame, at its largest size during any animation, stays at least 48 px clear of the headline and of every other text. "
             "Size the frame from the space left below the headline, not from the whole canvas; a scale-up must be planned against that space. The headline is never covered."]
    for source in sorted(mine):
        users = [i for i, sc in enumerate(plan.scenes, 1) if source in sc.idea]
        if len(users) > 1:
            place = users.index(n) + 1
            rules.append(f"THE SAME PICTURE ({source}) appears in scenes {', '.join(map(str, users))}; this is time {place} of {len(users)}. Each appearance must look different from the others: "
                         "show a different part of it (crop the frame to another region with clipPath or a different object-position; the facts list the picture's regions), "
                         "use a different camera move (push-in, slow pan, a highlighted region, a callout) and a different frame size, position and headline placement. "
                         "Never repeat the previous scene's layout with only a small shift.")
    return rules


SCENE_ROUTE = "motion_graphic_designer"
SCENE_ATTEMPTS = 3          # the first answer and two corrections

_EXPLAIN = (
    (r"unreadable on a phone", "متن خیلی کوچک است (زیر ۳۶ پیکسل)"), (r"must start with s\d+-", "شناسه‌ها با پیشوند صحنه شروع نمی‌شوند"),
    (r"CSS transition|CSS animation|@keyframes", "از transition/انیمیشن CSS استفاده کرده که مجاز نیست"), (r"timers|requestAnimationFrame", "از تایمر استفاده کرده که مجاز نیست"),
    (r"Math\.random", "از Math.random استفاده کرده"), (r"gsap\.\*", "مستقیم از gsap استفاده کرده به‌جای timeline"), (r"network access|fetch", "درخواست شبکه داشته"),
    (r"fonts other than", "فونت غیرمجاز"), (r"viewport units", "واحد vw/vh استفاده شده"), (r"<img>|<br>|<script>|<style>|is not allowed in scenes_html", "تگ غیرمجاز در صحنه"),
    (r"outside the page", "لینک یا منبع بیرونی"), (r"event attribute", "ویژگی رویداد (onclick…) غیرمجاز"), (r"duplicate element ids", "شناسه‌های تکراری"),
    (r"never adds an animation", "هیچ انیمیشنی اضافه نکرده"), (r"almost no text", "صحنه تقریباً متنی ندارد"), (r"splitting text into letters", "متن را به حروف تقسیم کرده"),
    (r"window|globalThis", "استفاده از window"), (r"innerHTML|outerHTML", "تزریق markup از JS"), (r"duration", "مدت نامعتبر"),
    (r"gsap_css_transform_conflict", "تداخل transform در CSS و انیمیشن"), (r"font_family_without_font_face", "فونت بدون تعریف"), (r"text_box_overflow|container_overflow", "متن از کادرش بیرون زده"),
    (r"contrast", "کنتراست متن کم است"), (r"content_overlap|text_occluded", "متن‌ها روی هم افتاده‌اند"),
)


def _close(code: str, open_at: int) -> tuple[int, int]:
    """Index of the parenthesis closing the one at ``open_at`` and the number of top-level arguments, skipping strings; (-1, 0) when unbalanced."""
    depth, args, i, quote = 0, 1, open_at, ""
    while i < len(code):
        ch = code[i]
        if quote:
            if ch == "\\":
                i += 1
            elif ch == quote:
                quote = ""
        elif ch in "\"'`":
            quote = ch
        elif ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
            if depth == 0:
                return i, args
        elif ch == "," and depth == 1:
            args += 1
        i += 1
    return -1, 0


_ARGS = {"to": 2, "from": 2, "set": 2, "fromTo": 3}


def repair_js(code: str, duration: float) -> str:
    """Rewrite the two mistakes models keep making instead of rejecting a scene for them: gsap.to/from/fromTo/set(...) outside the timeline becomes
    tl.to(..., 0) (it would start at time 0 anyway), and repeat:-1 becomes the finite count that covers the clip. Anything else is left for the validator."""
    position = 0
    while True:
        found = re.compile(r"\bgsap\.(to|from|fromTo|set)\s*\(").search(code, position)
        if not found:
            break
        end, args = _close(code, found.end() - 1)
        if end < 0 or args != _ARGS[found[1]]:
            position = found.end()                                   # not a shape we can move safely
            continue
        code = code[:found.start()] + f"tl.{found[1]}" + code[found.end() - 1:end] + ", 0)" + code[end + 1:]
        position = found.start() + 3

    def finite(match: re.Match) -> str:
        left, right = code.rfind("{", 0, match.start()), code.find("}", match.end())
        span = code[left if left >= 0 else 0:right if right >= 0 else len(code)]
        each = re.search(r"\bduration\s*:\s*(\d+(?:\.\d+)?)", span)
        length = float(each[1]) if each and float(each[1]) > 0 else 1.0
        return f"repeat: {min(60, max(1, int(duration / length + 1)))}"
    return re.sub(r"\brepeat\s*:\s*-1\b", finite, code)


def explain_problem(text: str) -> str:
    """A validator or check message as one short Persian phrase for the person watching (the technical text is a fallback)."""
    for pattern, phrase in _EXPLAIN:
        if re.search(pattern, text, re.I):
            return phrase
    return text.strip()[:90]


def plainness_problems(draft) -> list[str]:
    """A scene that is valid but bare: few animation calls, few elements. These are sent back with the reasons (they never make a scene fail)."""
    moves = len(re.findall(r"\b(?:tl|HM)\s*\.", draft.build_js)) + len(re.findall(r"\bHM\.", draft.update_js))
    tags = len(re.findall(r"<(?:div|p|span|svg|path|rect|circle|line|g|img|polygon|ellipse|h1|h2)\b", draft.html))
    out = []
    if moves < 8:
        out.append(f"only {moves} animation calls: write at least 8 (an entrance for every layer, something that keeps moving, callouts one after another)")
    if tags < 7:
        out.append(f"only {tags} elements: build at least three layers (a background treatment, an illustration or diagram that explains the point, the headline and small details)")
    return out


def author_scene(plan: MotionPlan, n: int, brief: str, *, context: str = "", used: list[str] | None = None, repairs: int = SCENE_ATTEMPTS - 1,
                 feedback: list[str] | None = None, on_retry=None, style: str = "") -> SceneDraft:
    """One validated scene. Rejections are fed back to the model (``on_retry(next_attempt, problems)`` tells the caller); ``feedback`` starts the
    conversation with problems an earlier check found in this scene. The caller falls back to a plain scene when this raises."""
    shot = plan.scenes[n-1].shotcraft_component
    if shot:
        parse_spec(shot.model_dump())
        if isinstance(shot,(TextColumnNative,CardFlipNative,BeforeAfterNative,CardStackNative)) and plan.format!="horizontal":
            raise CreativeUnavailable("این کامپوننت فعلاً فقط طراحی افقیِ بررسی‌شده دارد.")
        if shot.caption != plan.scenes[n-1].headline.strip():
            raise CreativeUnavailable("متن کامپوننت باید دقیقاً مطابق عنوان تأییدشدهٔ صحنه باشد.")
        if not shotcraft_min_seconds(shot) <= plan.scenes[n-1].end-plan.scenes[n-1].start <= 12:
            raise CreativeUnavailable(f"کامپوننت Shotcraft برای این متن به {shotcraft_min_seconds(shot):g} تا ۱۲ ثانیه نیاز دارد؛ مکث خواندن حذف یا رندر ساده جایگزین نمی‌شود.")
        return SceneDraft(html=f'<div id="s{n}-shotcraft-slot"></div>',build_js='tl.to({}, {duration:.001}, 0);',timebase="local",shotcraft_component=shot)
    spec = plan.scenes[n - 1].native_component
    if spec:
        from .native_motion import SUPPORTED, content_problems
        if spec.resource_id not in SUPPORTED:
            raise CreativeUnavailable("کامپوننت هنوز از آزمون اجرایی عبور نکرده است؛ طراحی ساده جایگزین نمی‌شود.")
        problems = content_problems(spec, plan.scenes[n-1].end-plan.scenes[n-1].start)
        if problems:
            raise CreativeUnavailable("پارامترهای محتوایی کامپوننت نیاز به اصلاح دارند: " + "; ".join(problems))
        return SceneDraft(html=f'<div id="s{n}-native-slot"></div>', build_js='tl.to({}, {duration:.001}, 0);', timebase="local", native_component=spec)
    request = scene_request(plan, n, brief, context, style)
    guide = SCENE_GUIDE.replace("sN", f"s{n}").replace("using ABSOLUTE times (T + offset)", "using LOCAL times (T=0, offset)")
    if direction_of(sc.narration for sc in plan.scenes) == "ltr":
        guide = guide.replace("- dir is rtl and text is right-aligned; wrap Latin names, URLs and numbers-with-units in dir=\"ltr\" elements.",
                              "- This clip is ENGLISH: the page is ltr and text is LEFT-aligned or centred (never right-aligned). Write the copy in English exactly as scripted. "
                              "Use font-family Inter (weights 100-900 are available; use 200-300 for large light display text, 400-500 for UI text). Ignore the Persian rules above (half-space, joining, digits).")
    problems: list[str] = list(feedback or [])
    for attempt in range(repairs + 1):
        user = request if not problems else request + "\n\nYour previous answer was rejected. Fix EVERY point and return the complete JSON again:\n- " + "\n- ".join(problems[:8])
        draft = llm.ask(SceneDraft, guide, user, route=SCENE_ROUTE if attempt == 0 else REPAIR_ROUTE, tokens=7000, attempts=2, used=used)
        draft.timebase = "local"
        draft.build_js, draft.update_js = repair_js(draft.build_js, plan.duration), repair_js(draft.update_js, plan.duration)
        problems = validate_page(_scene_page(n, draft, plan))
        problems += [f"every id must start with s{n}-: {i}" for i in dict.fromkeys(re.findall(r'\bid="(?!s%d-)([^"]+)"' % n, draft.html))][:3]
        from .reel_designer import svg_problems
        problems += svg_problems(draft.html)                  # an invalid path d would only surface later as a browser error that names no scene
        if not problems:
            thin = plainness_problems(draft)                  # valid, but only a title with little around it: sent back while a correction is left, accepted on the last attempt
            if not thin or attempt >= repairs:
                scene_ = plan.scenes[n - 1]
                lifted = add_motion_floor(draft, n, scene_.end - scene_.start)
                if lifted is not draft and not validate_page(_scene_page(n, lifted, plan)):
                    return lifted
                return draft
            problems = thin
        log.warning("scene %d rejected (attempt %d): %s", n, attempt + 1, problems[:3])
        if on_retry and attempt < repairs:
            on_retry(attempt + 2, problems)
    raise CreativeUnavailable(f"scene {n} did not pass validation: " + "; ".join(problems[:3]))


def fallback_scene(plan: MotionPlan, n: int) -> SceneDraft:
    """A plain, always-valid scene for the planned headline: used when a designer's scene could not be validated."""
    scene = plan.scenes[n - 1]
    accent = plan.palette.accent
    width, height = FORMATS[plan.format]
    size = 150 if width >= 1080 and height > width else 120
    if direction_of([scene.narration]) == "ltr":
        side, align, face, weight = "left", "left", "Inter", 300
    else:
        side, align, face, weight = "right", "right", "Ray", 900
        font = font_catalog.get(font_catalog.resolve(plan.title_font, font_catalog.DEFAULT_TITLE))
        if font and font["id"] != "ray":
            face = f"'{font['family']}'"
            weight = max(font["weights"]) if font["weights"] else 400
    return SceneDraft(
        html=f'<div class="s{n}-bar"></div><p class="s{n}-head"><span class="hm-mask"><span class="hm-rise">{escape(scene.headline)}</span></span></p>',
        css=(f"#s{n} .s{n}-bar{{position:absolute;{side}:{int(width*.08)}px;top:{int(height*.4)}px;width:160px;height:14px;background:{accent}}}"
             f"#s{n} .s{n}-head{{position:absolute;right:{int(width*.08)}px;left:{int(width*.08)}px;top:{int(height*.4)+50}px;margin:0;text-align:{align};font:{weight} {size}px/1.4 {face}}}"),
        build_js=f'HM.fadeUp("#s{n} .s{n}-bar", {scene.start + 0.15:g});\nHM.rise("#s{n} .hm-rise", {scene.start + 0.35:g});')


# The entrance library: (energy 0-1, what it says). The planner picks from it by what the cut means; `choose_entrance` is the fallback.
ENTRANCE_LIBRARY = {
    "fade": (0.1, "the same idea continues; calm, quiet continuity"),
    "blur": (0.2, "soft focus pull: reflective, emotional or dreamy shifts"),
    "zoom": (0.45, "settle in on a detail: going deeper, focus, a product close-up"),
    "rise": (0.45, "building up: growth, a result forming"),
    "push": (0.5, "next step in a sequence: then, after, step two"),
    "iris": (0.55, "a reveal or landing: the answer, the name, the closing line"),
    "shutter": (0.6, "precise and technical: tools, interface, features"),
    "slice": (0.7, "fast hard-edged sweep: energetic, punchy changes of topic"),
    "diamond": (0.85, "bold brand accent with a coloured edge: use rarely, for a big turn"),
}
ENTRANCES = tuple(ENTRANCE_LIBRARY)
PLAN_GUIDE = PLAN_GUIDE.replace("@ENTRANCES@", "; ".join(f"{k} ({v[1]})" for k, v in ENTRANCE_LIBRARY.items()))
_CALM = re.compile(r"calm|soft|elegant|minimal|quiet|gentle|premium|apple|آرام|ظریف|مینیمال|ملایم", re.I)
_FAST = re.compile(r"fast|bold|energetic|dynamic|punchy|kinetic|loud|پرانرژی|پویا|تند|جسور", re.I)
_STEP = re.compile(r"\b(then|next|after|step|first|second|finally)\b|سپس|بعد|مرحله|اول|دوم|نهایت", re.I)
_TECH = re.compile(r"tool|interface|feature|timeline|editor|screen|app\b|ابزار|ویژگی|تایم‌لاین|صفحه|ادیتور", re.I)
_SOFT = re.compile(r"dream|feel|imagine|memory|idea|what if|تصور|حس|خیال|ایده|\?|؟", re.I)


def choose_entrance(plan: MotionPlan, n: int, previous: str | None = None) -> str:
    """The entrance for scene n (n >= 2), from the film's style and the scene's own words; never from its position in a rotation."""
    scene = plan.scenes[n - 1]
    style = f"{plan.design_direction} {plan.signature} {plan.summary}"
    target = 0.25 if _CALM.search(style) else 0.7 if _FAST.search(style) else 0.5
    words = len(scene.narration.split())
    text = f"{scene.headline} {scene.idea} {scene.narration}"
    if words and words <= 7: target += 0.1                              # a short line wants a sharper cut
    if words >= 22: target -= 0.1
    last = n == len(plan.scenes)
    bonus = {name: 0.0 for name in ENTRANCE_LIBRARY}
    if last: bonus["iris"] += 0.3; bonus["zoom"] += 0.15
    if _STEP.search(text): bonus["push"] += 0.3
    if _TECH.search(text): bonus["shutter"] += 0.2; bonus["zoom"] += 0.1
    if _SOFT.search(text): bonus["blur"] += 0.25; bonus["fade"] += 0.1
    if scene.native_component or scene.shotcraft_component: bonus["fade"] += 0.2
    def score(name: str) -> float:
        return -abs(ENTRANCE_LIBRARY[name][0] - target) + bonus[name] - (0.5 if name == previous else 0.0) - (0.25 if name == "diamond" and target < 0.7 else 0.0)
    return max(ENTRANCE_LIBRARY, key=score)


from .captions import layer as captions_layer


def assemble_scenes(plan: MotionPlan, drafts: list[SceneDraft], audio: list[dict] | None = None) -> MotionPage:
    """The clip: every scene in its own layer, entrance wipes added here, each scene's code isolated in its own function."""
    width, height = FORMATS[plan.format]
    palette = plan.palette
    html, css, build, update, native, shotcraft = [], [], [], [], [], []
    images: list[dict] = []
    page_direction = direction_of(sc.narration for sc in plan.scenes)
    from . import captions as caption_design
    caption_look = caption_design.choose_style(getattr(plan, "caption_style", ""), (plan.title or "") + "|" + (plan.signature or ""))
    caption_body = (font_catalog.get(font_catalog.resolve(plan.body_font, font_catalog.DEFAULT_BODY)) or {}).get("family") or "Ray"
    caption_title = (font_catalog.get(font_catalog.resolve(plan.title_font, font_catalog.DEFAULT_TITLE)) or {}).get("family") or caption_body
    chosen: list[str] = []
    corners = [(width / 2, height / 2), (width * .85, height * .75), (width * .15, height * .25), (width / 2, height * .9), (width * .85, height * .2), (width * .2, height * .8)]
    for n, (scene, draft) in enumerate(zip(plan.scenes, drafts), 1):
        if draft.shotcraft_component:
            instance = f"s{n}-shotcraft"
            shotcraft.append(ShotcraftMount(spec=draft.shotcraft_component,instance=instance,start=scene.start,duration=scene.end-scene.start,format=plan.format))
            html.append(f'<section class="hm-scene" id="s{n}"><div id="{instance}-slot"></div></section>')
            css.append(f'#s{n}{{background:{palette.bg};color:{palette.ink};opacity:0}}')
            build.append(f'tl.set("#s{n}", {{opacity:1}}, {scene.start:g});')
            if n < len(plan.scenes):
                build.append(f'tl.set("#s{n}", {{opacity:0}}, {scene.end:g});')
            continue
        if draft.native_component:
            instance = f"s{n}-native"
            native.append({"spec": draft.native_component.model_dump(), "instance": instance, "duration": scene.end - scene.start})
            html.append(f'<section class="hm-scene" id="s{n}"><div id="{instance}-host" class="clip" data-composition-id="{instance}" data-composition-src="compositions/{instance}.html" data-start="{scene.start:g}" data-duration="{scene.end-scene.start:g}" data-track-index="2" style="position:absolute;inset:0"></div></section>')
            css.append(f'#s{n}{{background:{palette.bg};color:{palette.ink};opacity:0}}')
            build.append(f'tl.set("#s{n}", {{opacity:1}}, {scene.start:g});')
            if n < len(plan.scenes):
                build.append(f'tl.set("#s{n}", {{opacity:0}}, {scene.end:g});')
            continue
        if draft.image_clip:
            clip = draft.image_clip
            video = (f'<video id="{clip["instance"]}" class="clip" src="assets/{clip["instance"]}.mp4" data-start="{scene.start:g}" data-duration="{round(scene.end - scene.start, 3):g}" '
                     'data-track-index="2" muted playsinline style="position:absolute;inset:0;width:100%;height:100%;object-fit:contain;background:#000"></video>')
            draft = draft.model_copy(update={"html": draft.html.replace(f'<div id="s{n}-image-slot"></div>', video)})
            images.append({**clip, "start": scene.start, "duration": round(scene.end - scene.start, 3)})
        captions = captions_layer(scene, n, palette, width, height, style=caption_look, font=caption_body, display_font=caption_title)
        if captions:
            draft = draft.model_copy(update={"html": draft.html + captions[0], "css": draft.css + "\n" + captions[1], "build_js": draft.build_js + "\n" + captions[2]})
        html.append(f'<section class="hm-scene" id="s{n}">{draft.html}</section>')
        css.append(f"#s{n}{{background:{palette.bg};color:{palette.ink}}}\n{scope_css(n, draft.css)}")
        if n > 1:
            x, y = corners[(n - 1) % len(corners)]
            kind = scene.transition if scene.transition in ENTRANCE_LIBRARY else choose_entrance(plan, n, chosen[-1] if chosen else None)
            chosen.append(kind)
            side = "left" if (n % 2 == 0) == (page_direction == "ltr") else "right"
            build.append(f'HM.wipe("#s{n}", {max(0.0, scene.start - 0.9):g}, {{kind: "{kind}", dir: "{side}", band: "{palette.accent}", x: {int(x)}, y: {int(y)}}});')
        # T and D (the scene's start and length) are real variables in its code: the designer's prompt names them, and a scene that writes T + 0.5
        # must not crash the page with "T is not defined".
        span = f"{scene.start:g}, {round(scene.end - scene.start, 3):g}"
        if draft.timebase == "local":
            build.append(f"HM._scene(tl, {span}, function (tl, T, D) {{\n{draft.build_js}\n}});")
        else:
            build.append(f"(function (T, D) {{\n{draft.build_js}\n}})({span});")
        if draft.update_js.strip():
            if draft.timebase == "local":
                update.append(f"(function (t, T, D) {{\n{draft.update_js}\n}})(t - {scene.start:g}, 0, {round(scene.end - scene.start, 3):g});")
            else:
                update.append(f"(function (t, T, D) {{\n{draft.update_js}\n}})(t, {span});")
    from .shotcraft import REVISION
    receipts = [{"scene": n, "resource_id": scene.shotcraft_id, "source_revision": REVISION,
                 "integration": "reference-guided-authoring", "native_remotion_execution": False}
                for n, scene in enumerate(plan.scenes, 1) if scene.shotcraft_id and not (scene.native_component or scene.shotcraft_component)]
    return MotionPage(title=plan.title, summary=plan.summary, format=plan.format, duration=plan.duration, direction=direction_of(sc.narration for sc in plan.scenes),
                      scenes_html="\n".join(html), css="\n".join(css), build_js="\n".join(build), update_js="\n".join(update), audio=list(audio or []), resource_receipts=receipts, native_components=native, image_clips=images, shotcraft_components=shotcraft)
