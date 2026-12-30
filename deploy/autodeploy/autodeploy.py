#!/usr/bin/env python3
"""Runs on the EditorGPT server every 2 minutes (systemd timer editor-autodeploy) and installs new commits of `main`. See README.md.

Everything about the running stack is read from Docker itself (compose labels, images, mounts), and nothing is replaced unless the live file is the
one git says was installed. The repository is public: the report holds only what this script writes, never container logs or settings.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(os.environ.get("AUTODEPLOY_ROOT", "/opt/editor-autodeploy"))
BRANCH = os.environ.get("AUTODEPLOY_BRANCH", "main")
PROJECT = os.environ.get("AUTODEPLOY_PROJECT", "ai-render")
SITE = os.environ.get("AUTODEPLOY_SITE", "https://editor.rafiei.co")
NODE_IMAGE = os.environ.get("AUTODEPLOY_NODE_IMAGE", "node:22-alpine")
MIN_FREE = float(os.environ.get("AUTODEPLOY_MIN_FREE_GB", "3")) * 1024 ** 3
HEALTH_SECONDS = int(os.environ.get("AUTODEPLOY_HEALTH_SECONDS", "240"))
REPO = ROOT / "repo"
STATE = ROOT / "state.json"
IMAGES = ROOT / "images.yml"                       # compose override of ours: only the image of each service we updated
WORKERS = ("celery-worker", "celery-transfer", "celery-beat")
CODE = ("app/", "brain/", "creative/", "engine/", "hermes/", "scripts/", "presets/", "assets/", "alembic/", "vendor/", "remotion/", "tools/tscaps/")
CODE_FILES = ("alembic.ini", "logging_config.py", "request_context.py")
# A new package, table or container setting is more than a file copy: the run stops and says so.
MANUAL = ("alembic/versions/", "requirements", "Dockerfile", "docker-compose", "remotion/package", "tools/tscaps/package")


class Stop(Exception):
    """Nothing (more) was installed. `kind` is the word in the report."""
    def __init__(self, kind: str, text: str):
        super().__init__(text)
        self.kind = kind


lines: list[str] = []


def say(text: str) -> None:
    lines.append(text)
    print(text, flush=True)


def sh(*args, input: str | None = None, check: bool = True, timeout: int = 900) -> str:
    try:
        r = subprocess.run([str(a) for a in args], input=input, text=True, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise Stop("FAIL", f"timeout: {' '.join(map(str, args[:3]))}")
    if check and r.returncode:
        print(r.stdout[-4000:], r.stderr[-4000:], file=sys.stderr, flush=True)          # the full text stays in this server's journal
        raise Stop("FAIL", f"command failed ({r.returncode}): {' '.join(map(str, args[:3]))}")
    return r.stdout


def git(*args, **kw) -> str:
    return sh("git", "-C", REPO, *args, **kw).strip()


def load() -> dict:
    return json.loads(STATE.read_text())


def save(state: dict) -> None:
    part = STATE.with_suffix(".part")
    part.write_text(json.dumps(state, indent=1))
    os.replace(part, STATE)


def is_code(path: str) -> bool:
    return path.startswith(CODE) or path in CODE_FILES


def is_web(path: str) -> bool:
    return path.startswith(("web/", "remotion/src/")) and not path.startswith("web/tests/")


def changed(old: str, new: str) -> list[str]:
    return [p for p in git("diff", "--name-only", "--no-renames", "-z", old, new).split("\0") if p]


def blobs(commit: str) -> dict[str, str]:
    out = {}
    for row in git("ls-tree", "-r", "-z", commit).split("\0"):
        if row:
            meta, path = row.split("\t", 1)
            out[path] = meta.split()[2]
    return out


def blob_id(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


# ── what is running ──────────────────────────────────────────────────────────

class Service:
    def __init__(self, info: dict):
        label = info["Config"]["Labels"]
        get = lambda name: label.get("com.docker.compose." + name, "")
        self.id, self.name = info["Id"], get("service")
        self.image = info["Config"]["Image"]
        self.hash = get("config-hash")
        self.files = [f for f in get("project.config_files").split(",") if f]
        self.dir = get("project.working_dir")
        self.env_files = [f for f in get("project.environment_file").split(",") if f]
        self.binds = sorted(((m["Destination"], m["Source"]) for m in info["Mounts"] if m["Type"] == "bind" and m["Destination"].startswith("/app/")),
                            key=lambda b: -len(b[0]))

    def host_path(self, path: str) -> Path | None:
        """Where a repository file really lives when a folder or file of the host is mounted over the image."""
        for inside, outside in self.binds:
            if "/app/" + path == inside or ("/app/" + path).startswith(inside + "/"):
                return Path(outside + ("/app/" + path)[len(inside):])
        return None

    def compose(self, files: list[str]) -> list[str]:
        return ["docker", "compose", "-p", PROJECT, "--project-directory", self.dir,
                *(a for f in self.env_files for a in ("--env-file", f)), *(a for f in files for a in ("-f", f))]


def running() -> dict[str, Service]:
    ids = sh("docker", "ps", "-q", "--no-trunc", "-f", f"label=com.docker.compose.project={PROJECT}").split()
    return {s.name: s for s in map(Service, json.loads(sh("docker", "inspect", *ids)))} if ids else {}


LIVE = """import hashlib,json,os,sys
out={}
for p in json.load(sys.stdin):
    f='/app/'+p
    try: d=os.readlink(f).encode() if os.path.islink(f) else open(f,'rb').read(); out[p]=hashlib.sha1(b'blob %d\\0'%len(d)+d).hexdigest()
    except OSError: out[p]=None
print(json.dumps(out))"""


def live(service: Service, paths: list[str]) -> dict[str, str | None]:
    return json.loads(sh("docker", "exec", "-i", service.id, "python", "-c", LIVE, input=json.dumps(paths)))


def same_config(service: Service) -> bool:
    if not service.files or not all(Path(f).is_file() for f in service.files):
        return False
    out = sh(*service.compose(service.files), "config", "--hash", service.name, check=False)
    return out.split()[-1:] == [service.hash]


def inventory(services: dict[str, Service], commit: str) -> None:
    tree = {p: b for p, b in blobs(commit).items() if is_code(p)}
    for s in services.values():
        say(f"service {s.name}: {s.image} | compose files: {', '.join(Path(f).name for f in s.files)}"
            + (f" | settings reproducible: {'yes' if same_config(s) else 'NO'}" if s.name in ("app", *WORKERS, "hermes") else ""))
    app = services.get("app")
    if app:
        for inside, outside in app.binds:
            say(f"mounted over the image: {inside} <- {outside}")
        now = live(app, list(tree))
        other = [p for p in tree if now[p] != tree[p]]
        say(f"app files that differ from {commit[:7]}: {len(other)} of {len(tree)}")
        for p in other[:80]:
            say(f"  {(now[p] or 'missing')[:12]} {p}")


# ── installing ───────────────────────────────────────────────────────────────

def accepted() -> dict[str, str]:
    """Live versions we looked at and decided to overwrite: `<blob id> <path>` per line in accept.txt."""
    path = REPO / "deploy/autodeploy/accept.txt"
    rows = [r.split(None, 1) for r in path.read_text().splitlines() if r.strip() and not r.startswith("#")] if path.exists() else []
    return {p.strip(): b for b, p in rows}


def check_live(targets: list[Service], paths: list[str], old: dict, new: dict) -> None:
    allow, bad = accepted(), {}
    for s in targets:
        for path, blob in live(s, paths).items():
            if blob not in (old.get(path), new.get(path)) and not (blob and allow.get(path) and blob.startswith(allow[path])):
                bad[path] = blob
    if bad:
        for path, blob in list(bad.items())[:40]:
            say(f"  live version {(blob or 'missing')[:12]} is not the one in git: {path}")
        raise Stop("CONFLICT", f"{len(bad)} file(s) were changed on the server outside git; nothing was installed")


def build_image(tag: str, base: str, base_commit: str, head: str, new: dict) -> None:
    """Always one layer on the same base image, holding everything changed since it: images do not pile up layer on layer."""
    context = ROOT / "context"
    shutil.rmtree(context, ignore_errors=True)
    (context / "files").mkdir(parents=True)
    paths = [p for p in changed(base_commit, head) if is_code(p)]
    for path in (p for p in paths if p in new):
        target = context / "files" / path
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO / path, target, follow_symlinks=False)
    (context / "gone.json").write_text(json.dumps([p for p in paths if p not in new]))
    (context / "Dockerfile").write_text(
        f"FROM {base}\nUSER root\nCOPY files/ /app/\nCOPY gone.json /tmp/gone.json\n"
        "RUN [\"python\", \"-c\", \"import json,os; [os.remove('/app/'+p) for p in json.load(open('/tmp/gone.json')) if os.path.exists('/app/'+p)]\"]\n")
    user = sh("docker", "image", "inspect", base, "--format", "{{.Config.User}}").strip()
    if user:
        with (context / "Dockerfile").open("a") as f: f.write(f"USER {user}\n")
    sh("docker", "build", "-q", "--pull=false", "-t", tag, context)
    shutil.rmtree(context, ignore_errors=True)


def smoke(tag: str) -> None:
    """The new code must at least import, without network, settings or data."""
    r = subprocess.run(["docker", "run", "--rm", "--network", "none", "--memory", "1500m", "-e", "JOBS_DIR=/tmp/jobs", "-e", "APP_ENV=development",
                        "--entrypoint", "sh", tag, "-c", "mkdir -p /tmp/jobs && python -c 'import app.main, app.celery_app, app.tasks'"],
                       capture_output=True, text=True, timeout=300)
    if r.returncode:
        for line in r.stderr.strip().splitlines()[-8:]:
            say("  " + line[:300])
        raise Stop("FAIL", "the new code does not import; nothing was installed")


def busy(app: Service) -> str:
    """What people's work is running now ('' = nobody). When it cannot be read, that counts as busy."""
    r = subprocess.run(["docker", "exec", "-i", app.id, "python", "-"], input=(REPO / "deploy/autodeploy/busy.py").read_text(),
                       capture_output=True, text=True, timeout=120)
    if r.returncode:
        print(r.stderr[-3000:], file=sys.stderr)
        return "the check itself failed"
    return r.stdout.strip()


def wait_for_work(app: Service) -> None:
    work = busy(app)
    if work: raise Stop("BUSY", f"waiting for running work to finish: {work}")


def healthy(names: list[str]) -> str:
    """'' when every updated service runs and the API reports its database, redis and worker."""
    why, end = "no answer", time.time() + HEALTH_SECONDS
    probe = ("import json,os,urllib.request as u,urllib.error as e\n"
             "h=os.environ.get('ALLOWED_HOSTS','localhost').split(',')[0].strip() or 'localhost'\n"
             "try: b=u.urlopen(u.Request('http://127.0.0.1:8000/api/health/ready',headers={'Host':h}),timeout=20).read()\n"
             "except e.HTTPError as x: b=x.read()\n"
             "print(','.join(k for k in ('database','redis','celery') if json.loads(b)['checks'][k]['status']!='pass'))")
    while time.time() < end:
        time.sleep(5)
        now = running()
        missing = [n for n in names if n not in now]
        if missing:
            why = "not running: " + ", ".join(missing); continue
        r = subprocess.run(["docker", "exec", now["app"].id, "python", "-c", probe], capture_output=True, text=True)
        why = "the API does not answer" if r.returncode else ("failing: " + r.stdout.strip() if r.stdout.strip() else "")
        if not why:
            restarts = sh("docker", "inspect", "--format", "{{.RestartCount}}", *(now[n].id for n in names)).split()
            if all(x == "0" for x in restarts):
                return ""
            why = "a service keeps restarting"
    return why


def up(services: list[Service], ours: bool) -> None:
    groups: dict[tuple, list[Service]] = {}
    for s in services:
        files = [f for f in s.files if f != str(IMAGES)] + [str(IMAGES)] if ours else s.files
        groups.setdefault((tuple(files), s.dir, tuple(s.env_files)), []).append(s)
    for (files, _, _), members in groups.items():
        sh(*members[0].compose(list(files)), "up", "-d", "--no-deps", "--no-build", "--pull", "never", *(s.name for s in members), timeout=600)


def backup_dir() -> Path:
    path = ROOT / "backups" / time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    path.mkdir(parents=True, exist_ok=True)
    for old in sorted((ROOT / "backups").iterdir())[:-10]:
        shutil.rmtree(old, ignore_errors=True)
    return path


def put(source: Path | None, target: Path) -> None:
    """Same inode: a file mounted by itself into a container would not see a replaced one."""
    if source is None:
        target.unlink(missing_ok=True)
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        with source.open("rb") as src, target.open("r+b") as dst:
            shutil.copyfileobj(src, dst); dst.truncate()
    else:
        shutil.copy2(source, target)


def install_code(state: dict, services: dict[str, Service], paths: list[str], head: str, prepare_only=None) -> None:
    app = services["app"]
    targets = [app, *(services[n] for n in WORKERS if n in services)]
    if any(p.startswith("hermes/") for p in paths) and "hermes" in services:
        targets.append(services["hermes"])
    old, new = blobs(state["deployed"]), blobs(head)
    for s in targets:
        if not same_config(s):
            raise Stop("CONFLICT", f"the settings {s.name} runs with cannot be reproduced from its compose files; nothing was installed")
    check_live(targets, paths, old, new)
    wait_for_work(app)                                                     # before the slow part, and again just before the switch

    built, tags = state.setdefault("built", {}), {}
    for image in dict.fromkeys(s.image for s in targets):
        origin = built.get(image) or {"base": image, "commit": state["deployed"]}
        tag = f"{image.rsplit(':', 1)[0]}:auto-{head[:7]}" + (f"-{len(tags) + 1}" if tags else "")
        build_image(tag, origin["base"], origin["commit"], head, new)
        smoke(tag)
        tags[image] = tag
        built[tag] = {**origin, "at": time.time()}
    if prepare_only:
        prepare_only()                                                     # the web build: everything that can fail comes before the switch

    save_built(state, built)
    wait_for_work(app)

    say("services: " + ", ".join(f"{s.name} {s.image.rsplit(':', 1)[-1]} -> {tags[s.image].rsplit(':', 1)[-1]}" for s in targets))
    saved, before = backup_dir(), IMAGES.read_text() if IMAGES.exists() else None
    mounted = {h: p for s in targets for p in paths if (h := s.host_path(p))}
    kept: dict[Path, Path | None] = {}
    names = [s.name for s in targets]
    try:
        for i, (host, path) in enumerate(mounted.items()):
            kept[host] = saved / f"{i}-{host.name}" if host.exists() else None
            if kept[host]: shutil.copy2(host, kept[host])
            put(REPO / path if path in new else None, host)
        # Services of ours that this run does not touch keep the image they already have.
        others = {s.name: {"image": s.image} for s in services.values() if str(IMAGES) in s.files}
        IMAGES.write_text(json.dumps({"services": {**others, **{s.name: {"image": tags[s.image]} for s in targets}}}, indent=1))
        up(targets, True)
        why = healthy(names)
        if why: raise Stop("FAIL", why)
    except BaseException as exc:
        for host, copy in kept.items(): put(copy, host)
        if before is not None: IMAGES.write_text(before)
        try:
            up(targets, False)
            again = healthy(names)
        except Exception as broken: again = str(broken)
        raise Stop("FAIL", f"{exc}; " + ("the previous version is back and healthy" if not again else f"THE PREVIOUS VERSION DID NOT COME BACK: {again}")) from exc
    if mounted: say(f"files updated in mounted folders: {len(mounted)}")
    save_built(state, built)


def save_built(state: dict, built: dict) -> None:
    """Remember our images; the oldest unused ones are removed (only ours, never the image they were made from)."""
    used = {s.image for s in running().values()}
    ours = sorted((t for t in built if t not in used), key=lambda t: -built[t]["at"])
    for tag in ours[2:]:
        sh("docker", "image", "rm", tag, check=False)
        del built[tag]
    state["built"] = built
    save(state)


# ── the page ─────────────────────────────────────────────────────────────────

def build_web(head: str) -> Path:
    script = ("(npm ci --no-audit --no-fund || npm ci --no-audit --no-fund --replace-registry-host=always --registry=https://registry.npmjs.org) "
              f"&& npx tsc --noEmit -p . && ASSET_TAG={head[:7]} npx vite build")
    r = subprocess.run(["docker", "run", "--rm", "--memory", "2g", "-v", f"{REPO}:/src", "-w", "/src/web", NODE_IMAGE, "sh", "-c", script],
                       capture_output=True, text=True, timeout=900)
    dist = REPO / "web/dist"
    if r.returncode or not (dist / "index.html").is_file():
        for line in (r.stdout + r.stderr).strip().splitlines()[-12:]: say("  " + line[:300])
        raise Stop("FAIL", "the page does not build; nothing was installed")
    return dist


def publish_web(dist: Path, target: Path, head: str) -> None:
    if not (target / "index.html").is_file():
        raise Stop("FAIL", f"the site's folder {target} was not found; the page was not changed")
    saved = backup_dir()
    files = sorted((p.relative_to(dist) for p in dist.rglob("*") if p.is_file()),
                   key=lambda p: (str(p) == "index.html", str(p) == "sw.js", p.parts[0] != "assets"))       # index.html last: it names files that must exist
    for name in files:
        to = target / name
        if to.exists() and name.parts[0] != "assets":
            (saved / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(to, saved / name)
        to.parent.mkdir(parents=True, exist_ok=True)
        part = to.with_name(to.name + ".part")
        shutil.copyfile(dist / name, part); part.chmod(0o644)
        os.replace(part, to)
    say(f"page: {len(files)} files published")
    try:
        page = urllib.request.urlopen(urllib.request.Request(f"{SITE}/studio", headers={"User-Agent": "Mozilla/5.0"}), timeout=20).read().decode("utf-8", "replace")
        say("page: the site serves the new version" if f"-{head[:7]}." in page else "page: WARNING, the site still answers with another version")
    except Exception as exc:
        say(f"page: could not be checked from the server ({type(exc).__name__})")


# ── one run ──────────────────────────────────────────────────────────────────

def deploy(state: dict, head: str) -> str:
    services = running()
    if "app" not in services:
        raise Stop("FAIL", f"no running app in the compose project {PROJECT}")
    paths = changed(state["deployed"], head)
    if not state.get("seen"):
        inventory(services, state["deployed"])
        state["seen"] = True
        save(state)
    manual = [p for p in paths if p.startswith(MANUAL)]
    if manual:
        for p in manual[:20]: say("  " + p)
        raise Stop("MANUAL", "this version needs more than a file copy (package, table or container setting); nothing was installed")
    code, web = [p for p in paths if is_code(p)], any(map(is_web, paths))
    if not code and not web:
        return "nothing to install in this version"
    for place in {str(ROOT), sh("docker", "info", "--format", "{{.DockerRootDir}}").strip()}:
        if Path(place).exists() and shutil.disk_usage(place).free < MIN_FREE:
            raise Stop("FAIL", f"less than {MIN_FREE / 1024 ** 3:.0f} GB free on the disk of {place}; nothing was installed")
    dist: list[Path] = []
    make_page = (lambda: dist.append(build_web(head))) if web else None
    if code: install_code(state, services, code, head, make_page)
    else: make_page()
    if dist:
        publish_web(dist[0], Path(services["app"].dir) / "web/dist", head)
    return f"installed: {len(code)} server file(s){', page' if web else ''}"


def report(head: str, kind: str) -> None:
    text = "\n".join([f"{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())} {kind} {head[:7]}", *lines]) + "\n"
    (ROOT / "last.txt").write_text(text)
    try:
        blob = git("hash-object", "-w", "--stdin", input=text)
        tree = git("mktree", input=f"100644 blob {blob}\tstatus.txt\n")
        me = ("-c", "user.name=autodeploy", "-c", "user.email=autodeploy@localhost")
        commit = git(*me, "commit-tree", tree, "-m", f"{kind} {head[:7]}")
        git("push", "-qf", "origin", f"{commit}:refs/heads/deploy-status")
    except Stop as exc:
        print(f"the report could not be pushed: {exc}", file=sys.stderr)


def main() -> None:
    lock = (ROOT / "lock").open("w")
    try: fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError: return
    state = load()
    git("fetch", "-q", "origin", BRANCH)
    head = git("rev-parse", "FETCH_HEAD")
    if head == state.get("tried"):
        return
    git("checkout", "-q", "-f", "--detach", head)
    try:
        say(deploy(state, head))
        kind = "OK"
        state["deployed"] = head
    except Stop as exc:
        kind = exc.kind
        say(str(exc))
    except Exception as exc:
        kind = "FAIL"
        import traceback; traceback.print_exc()
        say(f"unexpected error: {type(exc).__name__}")
    if kind == "BUSY":                                                     # tried again in 2 minutes; reported once
        if state.get("busy") != head:
            state["busy"] = head; save(state); report(head, kind)
        return
    state["tried"] = head                                                  # every other outcome waits for the next commit
    save(state)
    report(head, kind)


if __name__ == "__main__":
    main()
