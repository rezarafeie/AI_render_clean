#!/usr/bin/env bash
# One time, from a machine that has `ssh direct` (the server the editor runs on) and `gh`: the server then installs new commits of main by itself.
# Safe to run again. HOST=<ssh name> chooses another server. Nothing running is touched: the first run only reports what it finds.
set -euo pipefail
HOST=${HOST:-direct}
REPO=rezarafeie/AI_render_clean
DEPLOYED=1adcb3b8d1492ff5b4efc6c63ffc469bf7cbf0c6      # the version installed by hand (release-fix54, page r36)

ssh "$HOST" 'test -f /opt/ai-render/web/dist/index.html && docker ps --format "{{.Names}}" | grep -qx ai-render-app-1' </dev/null \
  || { echo "EditorGPT is not running on '$HOST'; nothing was installed."; exit 1; }
pub=$(ssh "$HOST" 'set -e; mkdir -p /opt/editor-autodeploy; chmod 700 /opt/editor-autodeploy; cd /opt/editor-autodeploy
  [ -f key ] || ssh-keygen -q -t ed25519 -N "" -C editor-autodeploy -f key; cat key.pub' </dev/null)
# The key can write only so that the server can push its report (branch deploy-status).
if gh repo deploy-key list -R "$REPO" | grep -qF "$(echo "$pub" | cut -d' ' -f2)"; then echo "(key already added)"
else echo "$pub" | gh repo deploy-key add - -R "$REPO" --title "editor-server autodeploy" --allow-write; fi

ssh "$HOST" "DEPLOYED=$DEPLOYED REPO=$REPO bash -s" <<'REMOTE'
set -euo pipefail
cd /opt/editor-autodeploy
grep -q '^github.com ' known_hosts 2>/dev/null || ssh-keyscan -t ed25519 github.com > known_hosts 2>/dev/null
cmd="ssh -i $PWD/key -o IdentitiesOnly=yes -o UserKnownHostsFile=$PWD/known_hosts"
[ -d repo/.git ] || { rm -rf repo; git -c core.sshCommand="$cmd" clone -q "git@github.com:$REPO.git" repo; }
git -C repo config core.sshCommand "$cmd"
[ -f state.json ] || echo "{\"deployed\": \"$DEPLOYED\"}" > state.json
cat > /etc/systemd/system/editor-autodeploy.service <<UNIT
[Unit]
Description=Install new EditorGPT versions from GitHub
After=docker.service network-online.target
[Service]
Type=oneshot
ExecStart=/bin/bash -c 'cd /opt/editor-autodeploy/repo && git fetch -q origin main && git show FETCH_HEAD:deploy/autodeploy/autodeploy.py > ../run.py && exec python3 ../run.py </dev/null'
TimeoutStartSec=60min
Nice=10
UNIT
cat > /etc/systemd/system/editor-autodeploy.timer <<UNIT
[Unit]
Description=Check GitHub for a new EditorGPT version
[Timer]
OnBootSec=3min
OnUnitInactiveSec=2min
[Install]
WantedBy=timers.target
UNIT
systemctl daemon-reload
systemctl enable --now editor-autodeploy.timer
systemctl start editor-autodeploy.service || journalctl -u editor-autodeploy -n 20 --no-pager
echo; cat last.txt
REMOTE
