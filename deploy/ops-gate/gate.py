#!/usr/bin/env python3
"""Command gate of the EditorGPT server: runs the shell script in the body of POST /_ops/run for whoever holds the token. See README.md.

It is root access. It listens on a socket file, no network port (the site's Caddy brings /_ops/* over HTTPS), knows only the token's SHA-256, answers 404 to everybody else,
writes every command to the journal, and locks itself after 30 days without use.
"""
import hashlib
import hmac
import os
import select
import signal
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(os.environ.get("OPS_GATE_ROOT", "/opt/ops-gate"))
SOCKET = os.environ.get("OPS_GATE_SOCKET", "/opt/ops-gate/gate.sock")
MAX_BODY, MAX_SECONDS, IDLE_LOCK = 32 * 1024 * 1024, 3600, 30 * 86400
slots = threading.BoundedSemaphore(6)


def allowed(header: str) -> bool:
    used = ROOT / "last-used"
    try:
        want = (ROOT / "token.sha256").read_text().strip()
        if time.time() - used.stat().st_mtime > IDLE_LOCK:
            return False
    except OSError:
        return False
    kind, _, token = header.partition(" ")
    ok = len(want) == 64 and kind.lower() == "bearer" and hmac.compare_digest(hashlib.sha256(token.strip().encode()).hexdigest(), want)
    if ok: used.touch()
    return ok


def log(text: str) -> None:
    print(text, file=sys.stderr, flush=True)


class Gate(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version, sys_version = "gate", ""
    timeout = 60

    def log_message(self, *_): pass

    def answer(self, status: int, text: str) -> None:
        body = text.encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = True

    def do_GET(self): self.answer(404, "not found\n")

    def do_POST(self):
        if self.path != "/_ops/run" or not allowed(self.headers.get("Authorization", "")):
            if self.path == "/_ops/run": log("refused")
            return self.answer(404, "not found\n")
        try:
            size, limit = int(self.headers.get("Content-Length", "")), int(self.headers.get("X-Timeout", "120"))
        except ValueError:
            return self.answer(400, "bad length or timeout\n")
        if not 0 < size <= MAX_BODY:
            return self.answer(413, "empty or too large\n")
        script = self.rfile.read(size)
        if len(script) != size: return
        if not slots.acquire(blocking=False):
            return self.answer(429, "too many commands at once\n")
        try: self.run(script, max(1, min(limit, MAX_SECONDS)))
        finally: slots.release()

    def piece(self, data: bytes) -> None:
        self.wfile.write(b"%x\r\n%s\r\n" % (len(data), data)); self.wfile.flush()

    def run(self, script: bytes, limit: int) -> None:
        log(f"run ({limit}s): {script[:4000].decode('utf-8', 'replace')}")
        self.send_response(200)
        for k, v in (("Content-Type", "text/plain; charset=utf-8"), ("Transfer-Encoding", "chunked"), ("Cache-Control", "no-store"), ("X-Accel-Buffering", "no")):
            self.send_header(k, v)
        self.end_headers()
        # The script goes in through a file, not an argument: no length limit, and it does not show in the process list.
        r, w = os.pipe()
        p = subprocess.Popen(["bash", f"/dev/fd/{r}"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             pass_fds=(r,), start_new_session=True, cwd="/root" if os.path.isdir("/root") and os.geteuid() == 0 else "/")
        os.close(r)

        def feed():
            try:
                with os.fdopen(w, "wb") as f: f.write(script)
            except OSError: pass
        threading.Thread(target=feed, daemon=True).start()
        late = threading.Event()

        def stop():
            late.set()
            try: os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError: pass
        timer = threading.Timer(limit, stop); timer.start()
        try:
            while True:
                ready = select.select([p.stdout, self.connection], [], [])[0]
                if self.connection in ready and not self.connection.recv(1, socket.MSG_PEEK): raise OSError("closed")
                if p.stdout in ready:
                    data = os.read(p.stdout.fileno(), 65536)
                    if not data: break
                    self.piece(data)
                elif ready: time.sleep(0.2)                                    # something else was sent on this connection: ignored
            code = "timeout" if late.is_set() else p.wait()
            log(f"exit {code}")
            self.piece(f"\n[exit {code}]\n".encode()); self.wfile.write(b"0\r\n\r\n")
        except OSError:                                                        # the caller went away: so does the command
            log("caller left"); stop()
        finally:
            timer.cancel(); p.stdout.close()
            p.wait()


class Server(ThreadingHTTPServer):
    address_family = socket.AF_UNIX

    def server_bind(self):
        Path(SOCKET).unlink(missing_ok=True)
        old = os.umask(0o177)                                                  # root only
        try: self.socket.bind(SOCKET)
        finally: os.umask(old)
        self.server_name, self.server_port = "ops-gate", 0

    def get_request(self):
        return self.socket.accept()[0], ("local", 0)


if __name__ == "__main__":
    Server(SOCKET, Gate).serve_forever()
