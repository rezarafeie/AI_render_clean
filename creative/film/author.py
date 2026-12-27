"""Writes one film's own code (film.js) on the neutral kit, builds its page, and applies small edits after somebody has looked at the pictures."""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

KIT = Path(__file__).resolve().parent / "kit"

API = """THE KIT (globals; there is nothing else, no network, no other library)
FILM = {total, phrases:[{say,see,text,at,dur,words:[{w,t,e}]}]} in film seconds.   word('کلمه', n=0) = second at which that spoken word is heard.
cl(x,a=0,b=1)  mix(a,b,p)  P(t,at,dur) 0..1  | eases on 0..1: out (fast then soft), inn, io (in-out), spring (small overshoot) | bump(t,at,dur) 0-1-0 | rnd(i,seed) fixed random 0..1 |
wave(t,i) slow idle -1..1 | track(t,[[time,value or [x,y,z],ease?],...]) a value through keys (the ease is that of arriving at the key; default io).
sfx(at,name,gain=1,pitch=1): declare every sound ONCE in init, at the moment its picture happens. Names: whoosh swish slide creak thud wood clack knock pop tap type click bell ding boing
 metal glass paper rope squeak engine brake bump rattle splash wind.
DOM/SVG: el('<div>..</div>', parent=#stage) -> element; css(e,{left:10,transform:'..'}); fit(text,width,maxSize,weight=700) font size that keeps a line inside a width. Font family: Film (400,500,700,800).
textBoxes(text,{width,cell,weight,max}) -> the letters of a Persian text filled with rectangles [{x,y,w,h}] (px, y down, centred on 0,0, big ones first).
SOLID THINGS (three.js r170 as THREE): W=world3d({fov,sky,ground,key,keyPower,fill,sun:[x,y,z],size,parent}) -> {scene,camera,renderer,light,hemi,canvas,look([x,y,z],[x,y,z],roll),draw(),screen(x,y,z)->[px,py]};
 a 1080x1920 transparent canvas inside #stage with a soft sun, sky light and shadows. sky, ground, key are colours; keyPower (about 3) and fill (about 1.5) are light STRENGTHS, plain numbers. mat(color,{roughness,metalness,...}); rbox(w,h,d,radius,colorOrMat) rounded box centred on its middle;
 cyl(rTop,rBottom,h,m); ball(r,m); mesh(geometry,m); rope(radius,m) with .set([[x,y,z],...]); label('متن',w,{color,weight,bg,h,pad}) flat Persian sign facing +z. Everything casts and receives shadows.
"""

GUIDE = """You are the designer and animator of one short vertical film (1080x1920). You write its whole picture as code: one JavaScript module, film.js, for this film only. You will be shown
stills of it later; get it right the first time all the same.

CONTRACT
- Define window.init = () => {...} (build everything once, declare the sounds) and window.render = (t) => {...} (set EVERYTHING from t alone; t can jump anywhere; the same t always gives the same
  picture). No Date, Math.random, timers, CSS transitions or animations, no state kept between frames. Physics is closed formulas or a table computed in init.
- The page has <div id="stage"> (1080x1920, position:relative, overflow hidden, dir=ltr). Persian text elements need dir="rtl" and white-space:nowrap.
- Put every moment on the spoken words: compute the key times once at the top with word('...'), then use those names. Something starts .03-.06 s before its word is heard.

"""  + API + """
HOW IT MUST LOOK
- One world, one light, one object from the first frame to the last. Real volume: objects are built of several well-proportioned parts with rounded edges, thickness, contact shadows, small true
  details (hinges, wheels with rims, feet, seams, handles), and are recognised in half a second. A bare box is not a fridge. Spend most of the code here.
- A palette of 3-4 rich colours taken from the story, one of them clearly leading; warm light, deep soft shadows; a ground with colour and a gradient or texture of its own, never white or grey emptiness.
  Few things at once, large in the frame, the main thing between y 430 and 1500; it is allowed to leave the frame while it moves. y<250 and y>1650 stay free of text (the app covers them).
- Text: at most one line on screen, 60-100 px, weight 700-800, one-line width up to 890 px, strong contrast; it belongs to the scene (a sign, a message, a label) wherever possible. Subtitles are
  not wanted. Interface parts (a message, a field) are few, big (text 44 px or more), and touch the world: they have thickness, shadow, and are moved by the same object.

HOW IT MUST MOVE
- The film never stands still and never drifts aimlessly: at each moment one thing leads, two or three others react (weight, swing, dust, a rope, springs), the camera breathes slowly.
- Motion has weight: things anticipate, accelerate, overshoot a little once and settle; heavy things slowly, light ones quickly. Enter .4-.7 s, leave .16-.3 s, camera moves .5-1.3 s in-out, starting
  .2-.4 s before the word. Falling is y = v*t - g*t*t/2 with rotation, not an ease. Stagger .03-.12 s.
- Never fade or cut from one scene to the next: the object or the camera carries the eye. The last position of one moment is the first of the next: use track() for every main object with one
  continuous list of keys for the whole film.
- The big moment gets a tiny pause before it, then everything lands at once with one hard sound, a small camera kick and dust or sparks.
- The first frame (t=0) is already a full picture in the middle of a movement. The end picture holds still enough to read for at least 1.5 s.

CRAFT
- Order in the file: times, colours, builders for each object, init, then render as a short readable list of what each object does. 350-520 lines at most; no comment longer than a few words.
- Camera: work out with the numbers that what matters is in the frame at each key time (visible height at distance d is 2*d*tan(fov/2); the width is .5625 of it). Leave air around it.
- +y up, +z to the viewer. In three.js x grows to the right. Persian is read from right to left: the first letter is at the right.
- Set visible/opacity/scale for every moment on both sides of its range. Dispose nothing but ropes. Under 350 meshes; repeated small things use InstancedMesh.

Answer with the whole film.js between the lines =====FILE===== and =====END=====, nothing else."""

EDIT_GUIDE = """You are improving a film you drew as code (film.js, one JavaScript module on a small kit). You get the code, what is wrong with its pictures, and usually the pictures themselves.
Repair the causes, precisely and generously: when something looks poor, rebuild that object or that moment properly; leave what is good alone. The contract stays: window.init and window.render(t),
everything a function of t, no state.

""" + API + """
Answer with one or more edits between the lines =====FILE===== and =====END=====, each exactly in this form:
<<<<<<< FIND
lines copied exactly from the current film.js, enough of them to be unique
=======
the new lines
>>>>>>> END
Every FIND must occur exactly once in the current code; keep it short (1-6 lines). To replace a long function, find its first line and rename it (add _old to its name), then insert the new
function before it."""


# Without this last line the model answered the storyboard with a prose shot list instead of code (2026-12-27).
ORDER = """

NOW WRITE THE PROGRAM. Not a plan, not a shot list, no explanation: your whole answer is the JavaScript source of film.js (window.init and window.render), starting with the line
=====FILE===== and ending with the line =====END====="""


def brief_of(idea: dict, script: dict, timeline: dict) -> str:
    rows = [{"at": p["at"], "end": round(p["at"] + p["dur"], 2), "say": p["say"], "words": [[w["w"], w["t"]] for w in p["words"]], "see": p["see"], "text": p["text"]} for p in timeline["phrases"]]
    return (f"THE FILM: {idea.get('title', '')}. {idea.get('story', '')}\nLOOK: {idea.get('look', '')}\nTHE PICTURE PEOPLE REMEMBER: {script.get('keep', '')}\nMUSIC: {script.get('music', '')}\n"
            f"TOTAL: {timeline['total']} s\nTHE SCRIPT WITH THE REAL TIMES OF THE VOICE (follow the story; where a described picture would be confusing, crowded or weak, choose a clearer and "
            "stronger one that tells the same thing):\n" + "\n".join(json.dumps(r, ensure_ascii=False) for r in rows))


def write(idea: dict, script: dict, timeline: dict, ask, *, tokens: int = 30000) -> str:
    code = ask(GUIDE, brief_of(idea, script, timeline) + ORDER, tokens)
    if "window.render" not in code:
        raise ValueError("the reply is not the film's code")
    return code


def apply_edits(code: str, reply: str) -> tuple[str, list[str]]:
    """The code with every edit that fits, and what could not be applied."""
    missed = []
    blocks = re.findall(r"<{5,} ?FIND\n(.*?)\n={5,}\n(.*?)\n?>{5,} ?END", reply, re.S)
    for old, new in blocks:
        if code.count(old) == 1:
            code = code.replace(old, new)
        else:
            missed.append(f"{code.count(old)}x: {old[:120]}")
    if not blocks:
        missed.append("no edit block in the reply")
    return code, missed


def page(work: Path, code: str, timeline: dict, fonts: list[tuple[str, Path]], *, blur=(), assets: list[Path] = ()) -> Path:
    """The project folder both the still pictures and the cloud worker render from."""
    public = work / "public"
    public.mkdir(parents=True, exist_ok=True)
    (work / "src").mkdir(exist_ok=True)
    faces = []
    for n, (weight, path) in enumerate(fonts):
        name = f"font{n}{path.suffix.lower()}"
        shutil.copyfile(path, public / name)
        faces.append(f"@font-face{{font-family:Film;font-weight:{weight};src:url({name})}}")
    for name in ("core.js", "three.module.min.js"):
        shutil.copyfile(KIT / name, public / name)
    shutil.copyfile(KIT / "render.mjs", work / "render.mjs")
    for path in assets:
        shutil.copyfile(path, public / path.name)
    data = {"total": timeline["total"], "phrases": timeline["phrases"]}
    (public / "film.js").write_text("import './core.js';\n" + code, encoding="utf-8")
    (public / "film.html").write_text(
        '<!doctype html><html lang="fa"><meta charset="utf-8"><style>' + "".join(faces)
        + "*{box-sizing:border-box;margin:0;padding:0}html,body{width:1080px;height:1920px;overflow:hidden;background:#000}"
          "#stage{position:relative;width:1080px;height:1920px;overflow:hidden;font-family:Film;direction:ltr}</style>"
        + '<body><div id="stage"></div><script>const FILM=' + json.dumps(data, ensure_ascii=False).replace("</", "<\\/") + ';window.FILM=FILM</script><script type="module" src="film.js"></script></body></html>',
        encoding="utf-8")
    meta = {"total": timeline["total"], "fps": 30, "width": 1080, "height": 1920}
    (public / "film.json").write_text(json.dumps({**meta, "blur": [list(b) for b in blur], "sub": 5}))
    (work / "src" / "timing.json").write_text(json.dumps(meta))
    for name in ("index.ts", "Scenes.tsx"):                 # the cloud worker's checks expect these names; an HTML film has nothing in them
        (work / "src" / name).write_text("// html film\n")
    return work
