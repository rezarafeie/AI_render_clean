#!/usr/bin/env bash
# One time, from the owner's Mac (needs `ssh direct` and `gh`). Run again to replace the token. `REMOVE=1` takes everything out.
# The token is made here and goes to the clipboard only; the server gets its SHA-256.
set -euo pipefail
HOST=${HOST:-direct}; SITE=editorgpt.ir; REF=${REF:-claude/awesome-cerf-kixp1k}
get() { gh api "repos/rezarafeie/AI_render_clean/contents/deploy/ops-gate/$1?ref=$REF" -H 'Accept: application/vnd.github.raw'; }
remote() { ssh "$HOST" "$@"; }

if [ "${REMOVE:-}" = 1 ]; then
  remote 'test ! -f /opt/ops-gate/server.sh || bash /opt/ops-gate/server.sh undo; systemctl disable -q --now ops-gate 2>/dev/null; rm -rf /opt/ops-gate /etc/systemd/system/ops-gate.service; systemctl daemon-reload; echo Removed.'
  exit
fi

command -v pbcopy >/dev/null || { echo "Run this on the Mac."; exit 1; }
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
for f in gate.py route.py server.sh; do get $f > "$tmp/$f"; test -s "$tmp/$f"; done
token=$(openssl rand -hex 32); hash=$(printf %s "$token" | shasum -a 256 | cut -d' ' -f1)
tar -czf - -C "$tmp" gate.py route.py server.sh | remote 'mkdir -p /opt/ops-gate && chmod 700 /opt/ops-gate && tar -xzf - --no-same-owner -C /opt/ops-gate'
remote "HASH=$hash SITE=$SITE bash /opt/ops-gate/server.sh install"
sleep 2
if [ "$(printf 'Authorization: Bearer %s' "$token" | curl -sS -m 30 -H @- --data-binary 'echo gate-ok' "https://$SITE/_ops/run" | head -1)" = gate-ok ]; then
  printf %s "$token" | pbcopy
  echo "Done. The token is on your clipboard: paste it only into Claude's secure form, not into the chat."
else
  remote 'SITE=editorgpt.ir bash /opt/ops-gate/server.sh undo; SITE=editorgpt.ir bash /opt/ops-gate/server.sh describe'
  echo "The gate did not answer from outside; everything was put back."; exit 1
fi
