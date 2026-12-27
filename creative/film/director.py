"""The film engine's first step: short, truly different stories. One is picked, and only that one gets a narration and pictures.

Nothing here offers a layout, a list of moves or a scene template: the idea decides the world, and the film's code is written for that world only.
"""
from __future__ import annotations

import json

IDEA_GUIDE = """You are a film director who makes short vertical motion films (Persian, 25-35 s, 1080x1920) that people watch twice. Each film is drawn by code written only
for it: HTML/CSS 3D, SVG, canvas, WebGL, plus at most one small sheet of generated cut-out pictures when the idea truly needs them. No filmed footage, no acting.

WHAT MAKES A FILM GOOD
- One idea carries it. The product's ability IS the event of the story, not something said beside the story. If the product could be swapped for any other, the idea is dead.
- One object, character or place is on screen from the first second to the last and changes: it is the problem at the start and the answer at the end. The eye never loses it.
- Second one shows something already moving that makes a person ask "what is this?". Never a title, a logo, a greeting or a question to the viewer.
- One real turn, between a quarter and two thirds of the film, that a viewer did not see coming but accepts at once. A short silence just before the biggest moment.
- With the sound off it is still understood: the action tells it, the few words on screen only sharpen it.
- It comes from life: a specific Iranian moment, place, habit or thing people know in their hands, looked at from an angle they have not seen. Not the first association.
- Cuts belong to the world of the film: one place turns into the next through its own material or object, or there are no cuts at all.
- The ending happens inside the same world and shows the act the viewer should do, with the same object.

KINDS THAT ARE DEAD ON ARRIVAL: a person with a laptop, light bulbs, rockets, gears, robots, glowing brains or orbs, floating app cards, before/after split screens, a phone that just
shows screens, text on a gradient, a list of features, a magic wand, "imagine that...", anything that reads as an advert template.

HOW TO WORK
Only short ideas now: no narration, no scene list. Think of at least thirty, then throw away: everyone's first association; anything close to a film already made or already refused (listed
in the brief: neither its object, its place, its genre nor its joke may return); anything code cannot draw beautifully; anything that is only pretty and has no story.
The ideas you give must be different STORIES, not one story with other jobs and objects. Test it: write each one as "someone wants X, but Y, so Z". If two of them give the same sentence, one
goes. The sentence "a tradesperson has no website, writes a request, and an object becomes the website" may appear at most once in the whole list. Vary who tells it (an object, a rumour, a
rival, a child, nobody at all), when it happens, whether it is funny, tense, tender or absurd, whether anything is spoken at all, and where the product enters: as the first cause, the last
line, the culprit, the misunderstanding. At least three must make a person laugh, at least one must move them, at least one must be a game the viewer plays along with.

WRITE LIKE A PERSON: simple spoken Persian a shopkeeper understands at first reading. Tell the story as you would to a friend in two or three short sentences. No poetic or film-school words.

ANSWER with one JSON object between the lines =====FILE===== and =====END=====, compact, no comments, texts in Persian:
{"ideas":[{"title":"2-4 words","story":"two or three short sentences: what we see first, what goes wrong or strange, how it ends","skeleton":"someone wants X, but Y, so Z (one line)",
"feel":"one or two words, such as funny or tender","first_second":"what is moving on screen in the first second, one short sentence","look":"place, main colours and material in one short line"}],
"best":["title of the strongest","title of the second"]}
"""


def propose(brief: str, made: list[str], ask, *, count: int = 10, tokens: int = 9000) -> dict:
    """`ask(system, user, tokens)` returns the text between the FILE markers. `made`: the films this person already has or refused (nothing of them may return)."""
    user = (f"THE BRIEF\n{brief.strip()}\n\nFILMS ALREADY MADE OR REFUSED (forbidden: their object, place, genre and joke)\n"
            + ("\n".join("- " + m for m in made) or "- none") + f"\n\nGive {count} ideas.")
    text = ask(IDEA_GUIDE, user, tokens)
    data = json.loads(text[text.index("{"): text.rindex("}") + 1])
    ideas = [i for i in data.get("ideas") or [] if i.get("title") and i.get("story")]
    if not ideas:
        raise ValueError("no usable idea came back")
    return {"ideas": ideas, "best": data.get("best") or []}


# Used by the next step, for the one chosen idea only.
NARRATION_RULES = """THE NARRATION
- Spoken Tehrani Persian, the way a witty friend talks. Phrases of 2 to 7 words, 45 to 70 words in the whole film, one thought per phrase, the important word last.
- The voice says why, the picture shows what. Never describe what is seen. The humour comes from a serious tone, not from funny words.
- No slogans, no exaggeration, no numbers or promises that were not given, no English word where people say a Persian one. Only the product abilities listed in the brief.
- Read every line aloud in your head; a line nobody would say to a friend is rewritten.
"""

SCRIPT_GUIDE = """You turn one chosen story into the script of a short vertical motion film (Persian, 24-34 s) that will be drawn entirely by code.

""" + NARRATION_RULES + """
THE FILM
- Open in the middle of the action: the first spoken word comes within half a second, while something already moves.
- The story decides how many phrases there are, where it is silent, and how it ends; do not even it out. Let the picture play alone where it is funnier or stronger than words, and leave a
  short silence before the biggest moment. Something visible changes at least every two and a half seconds.
- The same object lives from the first frame to the last. One place, one light, a continuous camera: a change of view is a move of the camera or of the object, not a new page.
- Text on screen: at most one short line at a time, never the narration word for word; usually the word that lands the joke, a sign, a message that is part of the scene.
- What the product did must be shown for real: the request typed in plain Persian, then the thing it made. The viewer must understand both without sound.
- The required ending happens in the same place with the same object; it is the last joke, not an advert card. The act the viewer should do is SHOWN: the word is sent, the answer with the link comes.
- Every picture must be something code can draw beautifully with simple solid shapes, light and shadow. No faces, no hands with fingers, no crowds.

ANSWER with one JSON object between the lines =====FILE===== and =====END=====, compact, no comments:
{"voice":"who speaks and in what mood, in English, one line","phrases":[{"say":"spoken phrase in Persian, or empty for a silent beat","pause":0.0,"see":"exactly what happens on screen during it, Persian, at most 35 words",
"text":"the line shown on screen, or empty"}],"music":"instruments, BPM and what it does at the turn, in English","keep":"the one picture people will remember, one sentence"}
`pause` = seconds of silence after the phrase; for a silent beat it is the beat's whole length."""


def script(idea: dict, brief: str, ask, *, tokens: int = 6000) -> dict:
    text = ask(SCRIPT_GUIDE, "THE BRIEF\n" + brief.strip() + "\n\nTHE CHOSEN STORY\n" + json.dumps(idea, ensure_ascii=False), tokens)
    data = json.loads(text[text.index("{"): text.rindex("}") + 1])
    if len([p for p in data.get("phrases") or [] if (p.get("say") or "").strip()]) < 3:
        raise ValueError("the script has no narration")
    return data
