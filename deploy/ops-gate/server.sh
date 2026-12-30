#!/usr/bin/env bash
# The part of install.sh that runs on the server:  server.sh install | undo | describe
# The editor's pages are served by the container editor-web (Caddy), behind Direct's Caddy. Only editor-web's own Caddyfile gets the route.
set -uo pipefail
WEB=${WEB:-editor-web}; SITE=${SITE:-editorgpt.ir}; DIR=${OPS_GATE_ROOT:-/opt/ops-gate}; INSIDE=/opt/ai-render
cd "$DIR" || exit 1

config() { # the Caddyfile as the host sees it, when it is mounted from the host
  docker inspect "$WEB" --format '{{range .Mounts}}{{if eq .Type "bind"}}{{.Destination}}|{{.Source}}{{"\n"}}{{end}}{{end}}' | while IFS='|' read -r in out; do
    case "$in" in /etc/caddy/Caddyfile) echo "$out" ;; /etc/caddy) echo "$out/Caddyfile" ;; esac; done | head -1
}
shared() { # the host's folder that the container sees as $INSIDE: the socket goes there, so no port and no firewall rule is needed
  docker inspect "$WEB" --format '{{range .Mounts}}{{if eq .Type "bind"}}{{.Destination}}|{{.Source}}{{"\n"}}{{end}}{{end}}' | awk -F'|' -v d="$INSIDE" '$1==d && !n++ {print $2}'
}
caddy_() { docker exec "$WEB" caddy "$1" --adapter caddyfile --config /etc/caddy/Caddyfile; }

describe() { # what Claude needs to adapt this script; no environment values, no password hashes
  echo "--- send these lines to Claude ---"
  docker inspect "$WEB" --format 'cmd: {{.Path}} {{.Args}}{{"\n"}}networks: {{range $n, $v := .NetworkSettings.Networks}}{{$n}} mode={{$.HostConfig.NetworkMode}} gateway={{$v.Gateway}} {{end}}{{"\n"}}{{range .Mounts}}mount: {{.Type}} {{.Source}} -> {{.Destination}}{{"\n"}}{{end}}'
  echo "--- $WEB Caddyfile"; docker exec "$WEB" cat /etc/caddy/Caddyfile | grep -viE 'basic_?auth|\$2[aby]\$|token|secret|password' | head -120
  echo "--- lines about $SITE in Direct's Caddyfile"; grep -n -A12 "$SITE" /opt/direct/deploy/Caddyfile | grep -viE 'token|secret|password' | head -40
  echo "--- firewall"; ufw status 2>/dev/null | head -20
  [ -f why.log ] && { echo "--- reason"; tail -5 why.log; }
}
undo() {
  local f; f=$(config)
  if [ -n "$f" ] && grep -q 'ops-gate' "$f"; then
    python3 route.py remove "$f" "$SITE" x > new.caddy && cat new.caddy > "$f" && caddy_ reload >/dev/null 2>&1
  fi
  systemctl disable -q --now ops-gate 2>/dev/null
  f=$(shared); [ -n "$f" ] && rm -rf "$f/.ops-gate"
  echo "The route and the gate are off."
}
give_up() { echo "$1" | tee why.log; undo; describe; exit 1; }

install() {
  umask 077; rm -f why.log
  docker inspect "$WEB" >/dev/null 2>&1 || { echo "There is no container $WEB; nothing was changed."; exit 1; }
  local f dir sock; f=$(config)
  [ -n "$f" ] && [ -f "$f" ] || give_up "the Caddyfile of $WEB is not a file of the host"
  dir=$(shared); [ -n "$dir" ] && [ -d "$dir" ] || give_up "$WEB does not share the folder $INSIDE with the host"
  mkdir -p "$dir/.ops-gate"; chmod 700 "$dir/.ops-gate"; sock=$dir/.ops-gate/gate.sock
  echo "$HASH" > token.sha256; touch last-used
  cat > /etc/systemd/system/ops-gate.service <<U
[Unit]
Description=EditorGPT command gate (root commands over HTTPS, token needed)
After=network.target docker.service
StartLimitIntervalSec=0
RequiresMountsFor=$dir
[Service]
Environment=OPS_GATE_SOCKET=$sock
ExecStart=/usr/bin/python3 $DIR/gate.py
Restart=always
RestartSec=5
[Install]
WantedBy=multi-user.target
U
  systemctl daemon-reload; systemctl enable -q ops-gate; systemctl restart ops-gate; sleep 2
  [ -S "$sock" ] || give_up "the gate did not start: $(journalctl -u ops-gate -n 3 --no-pager 2>/dev/null | tail -1)"
  docker exec "$WEB" test -S "$INSIDE/.ops-gate/gate.sock" || give_up "$WEB does not see the gate's socket"
  cp -p "$f" Caddyfile.before
  python3 route.py add "$f" "$SITE" "unix/$INSIDE/.ops-gate/gate.sock" > new.caddy 2> why.log || give_up "$(cat why.log)"
  cat new.caddy > "$f"                                              # same inode: a file mounted by itself would not see a replaced one
  docker exec "$WEB" grep -q ops-gate /etc/caddy/Caddyfile || { cat Caddyfile.before > "$f"; give_up "$WEB does not see the changed file"; }
  caddy_ validate > why.log 2>&1 || { cat Caddyfile.before > "$f"; give_up "Caddy refused the route: $(tail -1 why.log | cut -c1-300)"; }
  caddy_ reload > why.log 2>&1 || { cat Caddyfile.before > "$f"; caddy_ reload >/dev/null 2>&1; give_up "Caddy did not reload: $(tail -1 why.log | cut -c1-300)"; }
  rm -f why.log
  echo "Gate installed (route in $f)."
}
"${1:?install, undo or describe}"
