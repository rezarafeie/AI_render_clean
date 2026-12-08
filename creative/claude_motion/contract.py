"""The art/scene contract that no compiler checks.

Illustrators write the art components in parallel, and every scene author sees only their signatures (props and defaults), never the drawing code. So one
illustrator can draw a component as an absolutely placed HTML block (`<div>`), while a scene author places it inside an `<Svg><g transform=...>` like the other
components. The build passes, and the component simply is not drawn: a bowl, an apple or a whole phone is missing from a scene while its label floats over an
empty table (film f7bf47b7, 2026-12-06: LentilSoupBowl, YogurtBowl and RedApple, scenes 7 and 8).

`repair` fixes that deterministically, without a model call: each component that is used inside an svg although it draws HTML gets a `<Name>__svg` twin (the same
component inside a <foreignObject> over the canvas), and exactly those usages are switched to the twin.
"""
from __future__ import annotations

import re

HTML_ROOTS = {"div", "span", "AbsoluteFill", "section", "main"}
SVG_PARENTS = {"svg", "Svg", "A.Svg", "g", "A.g"}
HTML_PARENTS = {"foreignObject", "div", "span", "AbsoluteFill", "Abs", "Pop", "section", "main"}
_DECL = re.compile(r"^export\s+const\s+([A-Za-z_]\w*)\b", re.M)
_ROOT = re.compile(r"(?:return\s*\(?|=>\s*\()\s*<([A-Za-z][\w.]*)")


def html_components(art_tsx: str) -> set[str]:
    """Art components whose outermost element is HTML (div/span/AbsoluteFill)."""
    starts = [(m.start(), m.group(1)) for m in _DECL.finditer(art_tsx)] + [(len(art_tsx), None)]
    out = set()
    for (begin, name), (end, _) in zip(starts, starts[1:]):
        root = _ROOT.search(art_tsx[begin:end])
        if root and root.group(1) in HTML_ROOTS and name not in {"Backdrop", "Defs", "Svg", "Shadow"}:
            out.add(name)
    return out


def _tags(code: str):
    """Yield (start, end, closing, name, self_closing) for every JSX tag; attributes may hold {expressions} with `>` and strings."""
    i, n = 0, len(code)
    while i < n:
        if code[i] != "<":
            i += 1
            continue
        j = i + 1
        closing = j < n and code[j] == "/"
        if closing:
            j += 1
        k = j
        while k < n and (code[k].isalnum() or code[k] in "._"):
            k += 1
        name = code[j:k]
        previous = code[i - 1] if i else " "
        if not name or not (name[0].isalpha()) or (not closing and (previous.isalnum() or previous in "_$")) or (previous == "." and False):
            i += 1
            continue
        depth, quote, p = 0, "", k
        while p < n:
            c = code[p]
            if quote:
                if c == quote and code[p - 1] != "\\":
                    quote = ""
            elif c in "\"'`" and depth >= 0:
                quote = c
            elif c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
            elif c == ">" and depth == 0:
                break
            p += 1
        if p >= n:
            return
        yield i, p + 1, closing, name, code[p - 1] == "/" and not closing
        i = p + 1


def offending(art_tsx: str, scenes_tsx: str) -> list[tuple[int, int, str, bool]]:
    """Usages of an HTML component inside an svg: (start, end, name, self_closing) of each opening tag."""
    html = html_components(art_tsx)
    if not html:
        return []
    stack: list[tuple[str, str, bool]] = []                # (tag name, context below it, renamed?)
    found: list[tuple[int, int, str, bool]] = []
    for start, end, closing, name, self_closing in _tags(scenes_tsx):
        if closing:
            for index in range(len(stack) - 1, -1, -1):
                if stack[index][0] == name:
                    del stack[index:]
                    break
            continue
        context = stack[-1][1] if stack else "html"
        short = name[2:] if name.startswith("A.") else name
        if short in html and context == "svg":
            found.append((start, end, short, self_closing))
        if not self_closing:
            inner = "svg" if name in SVG_PARENTS else ("html" if name in HTML_PARENTS else context)
            stack.append((name, inner, short in html and context == "svg"))
    return found


def repair(art_tsx: str, scenes_tsx: str) -> tuple[str, str, list[str]]:
    """(art, scenes, names that got a twin)."""
    hits = offending(art_tsx, scenes_tsx)
    if not hits:
        return art_tsx, scenes_tsx, []
    names = list(dict.fromkeys(name for _, _, name, _ in hits))
    # rename the opening tags (back to front so positions stay valid); a non-self-closing one also renames its closing tag
    edits: list[tuple[int, int, str]] = []
    pending: dict[str, int] = {}
    for start, end, name, self_closing in hits:
        text = scenes_tsx[start:end]
        prefix = "A." if text.startswith("<A.") else ""
        edits.append((start, start + 1 + len(prefix) + len(name), f"<{prefix}{name}__svg"))
        if not self_closing:
            pending[prefix + name] = pending.get(prefix + name, 0) + 1
    if pending:
        for start, end, closing, name, _ in _tags(scenes_tsx):
            if closing and pending.get(name):
                edits.append((start, end, f"</{name}__svg>"))
                pending[name] -= 1
    out = scenes_tsx
    for begin, end, text in sorted(edits, reverse=True):
        out = out[:begin] + text + out[end:]
    twins = "\n".join(
        f"export const {name}__svg: React.FC<any> = (props) => <foreignObject x={{0}} y={{0}} width={{1080}} height={{1920}} style={{{{overflow: 'visible'}}}}><{name} {{...props}} /></foreignObject>;"
        for name in names)
    return art_tsx.rstrip() + "\n\n/* twins of components that draw HTML but are placed inside an svg (creative/claude_motion/contract.py) */\n" + twins + "\n", out, names
