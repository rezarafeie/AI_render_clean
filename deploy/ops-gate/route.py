#!/usr/bin/env python3
"""route.py add|remove <Caddyfile> <host> <port>: puts the /_ops/* route first in the host's site block (or takes it out). Prints the new file."""
import re
import sys

START, END = "\t# >>> ops-gate", "\t# <<< ops-gate"


def remove(text: str) -> str:
    return re.sub(re.escape(START) + r".*?" + re.escape(END) + r"\n", "", text, flags=re.S)


def add(text: str, host: str, port: str) -> str:
    rows, found, depth = remove(text).splitlines(), [], 0
    for i, row in enumerate(rows):
        code = re.sub(r"(^|\s)#.*", "", row).rstrip()
        if depth == 0 and code.endswith("{"):
            names = [re.sub(r"^https?://|:\d+$", "", n.strip()) for n in re.split(r"[,\s]+", code[:-1]) if n.strip()]
            if host in names: found.append(i)
        depth += len(re.findall(r"(?:^|\s)\{$", code)) - (code.strip() == "}")
    if len(found) != 1:
        sys.exit(f"{len(found)} site blocks for {host}; expected one on a line of its own")
    rows[found[0] + 1:found[0] + 1] = [START, "\thandle /_ops/* {", f"\t\treverse_proxy 127.0.0.1:{port} {{", "\t\t\tflush_interval -1", "\t\t}", "\t}", END]
    return "\n".join(rows) + "\n"


if __name__ == "__main__":
    action, path, host, port = sys.argv[1:5]
    source = open(path).read()
    sys.stdout.write(add(source, host, port) if action == "add" else remove(source))
