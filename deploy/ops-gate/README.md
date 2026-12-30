# Command gate

Cloud sessions have no SSH: their only way out is HTTPS. This gate runs a shell script on the EditorGPT server for whoever holds the token.

    deploy/ops-gate/ops 'docker ps'          T=600 deploy/ops-gate/ops < script.sh

**It is root on the whole server** (other projects on it included). So:

- the token is made on the owner's Mac and kept only as a network secret of the `EditorGPT` cloud environment; the server knows its SHA-256;
- every command is in the server's journal (`journalctl -u ops-gate`): never put a password in a command;
- anybody without the token gets 404; the gate locks itself after 30 days without use (`touch /opt/ops-gate/last-used` opens it);
- a command stops when its caller leaves or its time is up (`T` seconds, at most 3600). Start longer work with `systemd-run`.

| | on the Mac |
|---|---|
| install, or replace the token | `install.sh` |
| switch off / on | `ssh direct systemctl stop ops-gate` / `start` |
| remove | `REMOVE=1 install.sh` |

The gate listens on a socket file in the folder `editor-web` already sees (no port, no firewall rule). The installer adds one route to the `editorgpt.ir` site in the Caddyfile of the container `editor-web`, keeps a copy, and puts it back when Caddy refuses it or the gate does
not answer from outside. The secret is added to every request to `editorgpt.ir` from that environment, so sign-in cannot be tested on that host there.
