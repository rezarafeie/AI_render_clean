#!/usr/bin/env python3
"""route.py add|remove <Caddyfile> <host> <upstream>: puts the /_ops/* route first in the host's site block (or takes it out). Prints the new file.
A file with one site block that does not name the host (a Caddy behind another one, ":80 {") is taken as that site."""
import re
import sys

START, END = "\t# >>> ops-gate", "\t# <<< ops-gate"


def remove(text: str) -> str:
    return re.sub(re.escape(START) + r".*?" + re.escape(END) + r"\n", "", text, flags=re.S)


def add(text: str, host: str, upstream: str) -> str:
    rows, found, sites, depth = remove(text).splitlines(), [], [], 0
    for i, row in enumerate(rows):
        code = re.sub(r"(^|\s)#.*", "", row).rstrip()
        if depth == 0 and code.endswith("{"):
            names = [re.sub(r"^https?://|:\d+$", "", n.strip()) for n in re.split(r"[,\s]+", code[:-1]) if n.strip()]
            if names and not names[0].startswith(("(", "&(")): sites.append(i)
            if host in names: found.append(i)
        depth += len(re.findall(r"(?:^|\s)\{$", code)) - (code.strip() == "}")
    if not found: found = sites if len(sites) == 1 else []
    if len(found) != 1:
        sys.exit(f"no single site block for {host} ({len(sites)} site blocks in the file)")
    rows[found[0] + 1:found[0] + 1] = [START, "\thandle /_ops/* {", f"\t\treverse_proxy {upstream} {{", "\t\t\tflush_interval -1", "\t\t}", "\t}", END]
    return "\n".join(rows) + "\n"


if __name__ == "__main__":
    action, path, host, upstream = sys.argv[1:5]
    source = open(path).read()
    sys.stdout.write(add(source, host, upstream) if action == "add" else remove(source))
