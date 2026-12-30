#!/usr/bin/env bash
# One time, from the owner's Mac (needs `ssh direct` and `gh`). Run again to replace the token. `REMOVE=1` takes everything out.
# The token is made here and goes to the clipboard only; the server gets its SHA-256.
set -euo pipefail
HOST=${HOST:-direct}; SITE=editorgpt.ir; REF=${REF:-claude/awesome-cerf-kixp1k}
get() { gh api "repos/rezarafeie/AI_render_clean/contents/deploy/ops-gate/$1?ref=$REF" -H 'Accept: application/vnd.github.raw'; }
remote() { ssh "$HOST" "$@"; }

if [ "${REMOVE:-}" = 1 ]; then
  remote 'bash -s' <<'R'
set -e
systemctl disable --now ops-gate 2>/dev/null || true
C=/etc/caddy/Caddyfile
if [ -f /opt/ops-gate/route.py ] && grep -q 'ops-gate' $C; then cp -p $C $C.before-ops-gate-removal; python3 /opt/ops-gate/route.py remove $C x 0 > /tmp/C.$$; cat /tmp/C.$$ > $C; rm /tmp/C.$$; systemctl reload caddy; fi
rm -rf /opt/ops-gate /etc/systemd/system/ops-gate.service; systemctl daemon-reload; echo "Removed."
R
  exit
fi

command -v pbcopy >/dev/null || { echo "Run this on the Mac."; exit 1; }
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
for f in gate.py route.py; do get $f > "$tmp/$f"; test -s "$tmp/$f"; done
token=$(openssl rand -hex 32); hash=$(printf %s "$token" | shasum -a 256 | cut -d' ' -f1)
tar -czf - -C "$tmp" gate.py route.py | remote 'mkdir -p /opt/ops-gate && chmod 700 /opt/ops-gate && tar -xzf - --no-same-owner -C /opt/ops-gate'
remote "HASH=$hash SITE=$SITE bash -s" <<'R'
set -euo pipefail
C=/etc/caddy/Caddyfile
if ! systemctl is-active -q caddy || ! grep -q "$SITE" $C 2>/dev/null; then
  echo "The web server is set up differently than expected; nothing was changed. Send these lines to Claude:"
  systemctl is-active caddy || true; docker ps --format '{{.Names}} {{.Image}} {{.Ports}}' | grep -i caddy || true
  grep -ln "$SITE" /etc/caddy/* /opt/*/deploy/Caddyfile /opt/*/Caddyfile 2>/dev/null || true
  exit 1
fi
cd /opt/ops-gate; umask 077; echo "$HASH" > token.sha256; touch last-used
cat > /etc/systemd/system/ops-gate.service <<U
[Unit]
Description=EditorGPT command gate (root commands over HTTPS, token needed)
After=network.target
[Service]
ExecStart=/usr/bin/python3 /opt/ops-gate/gate.py
Restart=always
RestartSec=3
[Install]
WantedBy=multi-user.target
U
systemctl daemon-reload; systemctl enable -q ops-gate; systemctl restart ops-gate
cp -p $C /opt/ops-gate/Caddyfile.before
python3 route.py add $C "$SITE" 8377 > new.caddy
caddy validate --adapter caddyfile --config new.caddy >/dev/null 2>validate.log || { tail -3 validate.log; echo "Caddy refused the route; it was not changed."; systemctl disable -q --now ops-gate; exit 1; }
cat new.caddy > $C
systemctl reload caddy || { cat Caddyfile.before > $C; systemctl reload caddy; echo "Caddy did not reload; put back."; exit 1; }
R
sleep 2
if [ "$(printf 'Authorization: Bearer %s' "$token" | curl -sS -m 30 -H @- --data-binary 'echo gate-ok' "https://$SITE/_ops/run" | head -1)" = gate-ok ]; then
  printf %s "$token" | pbcopy
  echo "Done. The token is on your clipboard: paste it only into Claude's secure form, not into the chat."
else
  remote 'cat /opt/ops-gate/Caddyfile.before > /etc/caddy/Caddyfile; systemctl reload caddy; systemctl disable -q --now ops-gate'
  echo "The gate did not answer from outside; everything was put back."; exit 1
fi
