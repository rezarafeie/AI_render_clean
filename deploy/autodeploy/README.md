# Automatic install from GitHub

The server looks at `main` every 2 minutes (systemd timer `editor-autodeploy`), installs a new commit once, and pushes the outcome to the branch
`deploy-status` (`status.txt`). The script is always read from the newest `main`, so a fix to it needs no visit to the server.

    git fetch origin deploy-status && git show FETCH_HEAD:status.txt

| word | meaning |
|---|---|
| `OK` | installed (or nothing in the commit concerns the server) |
| `BUSY` | somebody's work is running; tried again every 2 minutes, reported once |
| `CONFLICT` | a file or setting on the server is not the one in git; nothing was installed |
| `MANUAL` | the commit needs a package, a table or a container setting; nothing was installed |
| `FAIL` | it did not build, or it was unhealthy and the previous version was put back (the report says which) |

What a run does: compares the live files with git → waits for running work → builds one layer on the hand-made image → imports the new code without
network → builds the page → switches `app` and the `celery-*` services (`hermes` only when `hermes/` changed) → checks database, redis and worker →
publishes the page, `index.html` last. Files that are mounted over the image (`presets`, `assets`, single files) are updated in their host folder too.

- **A CONFLICT we want to overwrite**: look at the live version first, then add `<blob id from the report> <path>` to `deploy/autodeploy/accept.txt`.
- **Install**: once, `install.sh`, from a machine with `ssh direct` and `gh`. The first run changes nothing: it reports the services and the differences.
- **On the server**: `/opt/editor-autodeploy` (state, last 10 backups); `journalctl -u editor-autodeploy`; pause with `systemctl stop editor-autodeploy.timer`.
- The report is public while the repository is public, so the script writes no container logs or settings into it.
- Not covered: Vercel relays, the RunPod worker images, the Pro agent container, and the landing page.
