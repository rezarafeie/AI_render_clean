"""Finished media lives in private R2, not on the server's disk.

`python -m app.media_sweeper [--apply]` (run every few minutes from the host's cron):

1. archive   - finished videos (a person's uploads, a film's final video, discovery clips, a job's raw/export videos) are copied to R2, the copy
               is verified (size read back from R2), a receipt `<file>.r2.json` is written next to the file (the same receipt `media_archive`
               already serves downloads/previews from, and restores from when an editing tool needs the file), and only then the local file goes.
2. scratch   - work files that are rebuilt on demand (the Remotion/webpack cache, the shot caches, a finished film's render scratch) are removed
               once their film/job has been quiet for a while.

Without --apply nothing is changed: it prints what it would do. A file that is younger than MIN_AGE (still being written or just rendered) is never touched.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import shutil
import sys
import time
from pathlib import Path

from app import media_archive
from app.config import settings

log = logging.getLogger("media_sweeper")

MIN_AGE = 20 * 60            # a video must have been quiet this long before it is archived
SCRATCH_AGE = 3 * 3600       # a film's / job's scratch goes after this long without a write
RAW_IDLE = 7 * 86400         # a job's raw source video is archived only after its whole folder has been idle this long
ACTIVE = {"queued", "writing", "checking", "rendering", "running", "pending", "building"}
VIDEOS = set(media_archive.VIDEO_TYPES)


def _root() -> Path:
    return Path(settings.JOBS_DIR).expanduser().resolve()


def _restoring(path: Path) -> bool:
    """True while `media_archive.materialize` holds this file's lock (the lock file itself stays behind after a restore, so its existence says nothing)."""
    import fcntl

    lock = path.with_name(path.name + ".r2.lock")
    if not lock.exists():
        return False
    try:
        with lock.open("a") as stream:
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
            fcntl.flock(stream, fcntl.LOCK_UN)
    except OSError:
        return True
    return False


def _quiet(path: Path, seconds: float) -> bool:
    try:
        return time.time() - path.stat().st_mtime > seconds
    except OSError:
        return False


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 ** 2), b""):
            digest.update(chunk)
    return digest.hexdigest()


def key_for(owner: str, digest: str, suffix: str) -> str:
    return f"media-archive/v1/{hashlib.sha256(str(owner).encode()).hexdigest()}/{digest}{suffix.lower()}"


def archive_file(path: Path, owner: str, *, apply: bool) -> tuple[str, int]:
    """One file to R2 and off the disk. Returns (what happened, bytes freed)."""
    path = path.resolve()
    first = path.stat()
    if not apply:
        return "would-archive", first.st_size
    store = media_archive._store()
    from boto3.s3.transfer import TransferConfig
    from botocore.exceptions import ClientError

    record = media_archive.receipt(path, owner)
    if record and (record["size"], record["mtime_ns"]) == (first.st_size, first.st_mtime_ns):
        digest, key = record["sha256"], record["key"]            # archived before: only the local copy is left over
    else:
        digest = _sha256(path)
        key = key_for(owner, digest, path.suffix)
    after = path.stat()
    if (after.st_size, after.st_mtime_ns) != (first.st_size, first.st_mtime_ns):
        return "changed-while-reading", 0
    try:
        remote = store.client.head_object(Bucket=store.bucket, Key=key)["ContentLength"]
    except ClientError as error:
        if error.response["Error"]["Code"] not in {"404", "NoSuchKey", "NotFound"}:
            raise
        remote = -1
    if remote != first.st_size:
        from app.render_cloud import relay
        if relay.host():                             # the server cannot upload more than ~24 KB to Cloudflare directly (render_cloud/relay.py)
            relay.put_file(store.client, store.bucket, key, path, content_type=media_archive.VIDEO_TYPES[path.suffix.lower()])
        else:
            store.client.upload_file(str(path), store.bucket, key, ExtraArgs={"ContentType": media_archive.VIDEO_TYPES[path.suffix.lower()]},
                                     Config=TransferConfig(multipart_threshold=64 * 1024 ** 2, multipart_chunksize=64 * 1024 ** 2, max_concurrency=2))
        remote = store.client.head_object(Bucket=store.bucket, Key=key)["ContentLength"]
    if remote != first.st_size:
        return "verify-failed", 0
    sidecar = path.with_name(path.name + ".r2.json")
    temporary = sidecar.with_name(sidecar.name + ".tmp")
    temporary.write_text(json.dumps({"path": path.relative_to(_root()).as_posix(), "key": key, "size": first.st_size,
                                     "mtime_ns": first.st_mtime_ns, "sha256": digest}))
    temporary.replace(sidecar)
    if media_archive.receipt(path, owner) is None:                # the receipt must read back as valid for this owner before the file goes
        return "receipt-invalid", 0
    path.unlink()
    return "archived", first.st_size


def _studio_targets(root: Path):
    studio = root / "studio"
    if not studio.is_dir():
        return
    for user in studio.iterdir():
        if not user.is_dir() or user.name == "profiles":
            continue
        for conversation in user.iterdir():
            if not conversation.is_dir():
                continue
            for item in (conversation / "attachments").glob("*") if (conversation / "attachments").is_dir() else ():
                yield item, user.name
            for motion in (conversation / "motion").glob("*/v*/motion.mp4"):
                yield motion, user.name
            for clip in (conversation / "discovery").glob("*/clips/*"):
                yield clip, user.name


def _job_targets(root: Path):
    from app import jobs

    for folder in root.iterdir():
        if not folder.is_dir() or folder.name == "studio" or not (folder / "exports").is_dir() and not (folder / "raw").is_dir():
            continue
        videos = [p for sub in ("exports", "raw") for p in (folder / sub).glob("*") if (folder / sub).is_dir()]
        if not any(p.suffix.lower() in VIDEOS and p.is_file() for p in videos):
            continue
        try:
            job = jobs.get_job(folder.name)
        except Exception:
            job = None
        owner = str(job.user_id or "") if job else ""
        if owner:
            # A job's exports are finished videos. Its raw source is read by every later step of the job (cuts, shots, a retry, an edit), and not every one of them
            # restores it from R2 first, so the raw video only goes once nothing in the job's folder has been written for a week.
            raw_may_go = _tree_quiet(folder, RAW_IDLE)
            for item in videos:
                if item.parent.name == "raw" and not raw_may_go:
                    continue
                yield item, owner


def archive_all(*, apply: bool, limit_bytes: int | None = None) -> dict:
    root = _root()
    totals = {"archived": 0, "bytes": 0, "skipped": 0, "failed": 0}
    seen = 0
    for source in (_studio_targets(root), _job_targets(root)):
        for path, owner in source:
            if path.suffix.lower() not in VIDEOS or not path.is_file() or path.is_symlink() or not _quiet(path, MIN_AGE):
                continue
            if _restoring(path):
                continue
            seen += 1
            try:
                result, freed = archive_file(path, owner, apply=apply)
            except Exception as error:
                totals["failed"] += 1
                log.warning("archive failed for %s: %s", path, str(error)[:200])
                continue
            if result in ("archived", "would-archive"):
                totals["archived"] += 1
                totals["bytes"] += freed
                print(f"{result} {freed / 1e6:.0f}MB {path.relative_to(root)}", flush=True)
            else:
                totals["skipped"] += 1
                print(f"{result} {path.relative_to(root)}", flush=True)
            if limit_bytes and totals["bytes"] >= limit_bytes:
                return totals
    totals["seen"] = seen
    return totals


def _tree_quiet(folder: Path, seconds: float) -> bool:
    newest = 0.0
    for current, _dirs, files in os.walk(folder):
        try:
            newest = max(newest, os.stat(current).st_mtime, *(os.stat(os.path.join(current, f)).st_mtime for f in files))
        except (OSError, ValueError):
            continue
    return time.time() - newest > seconds


def _film_idle(film: Path) -> bool:
    try:
        record = json.loads((film / "motion.json").read_text())
    except (OSError, ValueError):
        return False
    return str(record.get("status")) not in ACTIVE and not record.get("running_change") and _quiet(film / "motion.json", SCRATCH_AGE)


def _film_status(film: Path) -> str:
    try:
        return str(json.loads((film / "motion.json").read_text()).get("status"))
    except (OSError, ValueError):
        return ""


def _scratch_dirs(root: Path):
    studio = root / "studio"
    for film in studio.glob("*/*/motion/*") if studio.is_dir() else ():
        if not film.is_dir() or not _film_idle(film):
            continue
        done = _film_status(film) == "completed"            # a failed film keeps its work folder: its retry resumes from there
        for version in film.glob("v*"):
            if (version / ".cache").is_dir():
                yield version / ".cache"
            if done and (version / "out").is_dir() and ((version / "motion.mp4").exists() or (version / "motion.mp4.r2.json").exists()):
                yield version / "out"
        if (film / "work").is_dir():
            yield film / "work" / ".cache"
            if done:
                yield film / "work"
    for work in root.glob("*/talking_reel_work"):
        if work.is_dir() and _tree_quiet(work, SCRATCH_AGE):
            yield from (p for p in work.rglob("shot_cache") if p.is_dir())
            yield from (p for p in work.rglob(".cache") if p.is_dir())


def scratch_all(*, apply: bool) -> dict:
    root = _root()
    total, count, seen = 0, 0, set()
    for folder in _scratch_dirs(root):
        folder = folder.resolve()
        if not folder.is_dir() or folder in seen or not folder.is_relative_to(root) or any(parent in seen for parent in folder.parents):
            continue
        seen.add(folder)
        size = sum(f.stat().st_size for f in folder.rglob("*") if f.is_file() and not f.is_symlink())
        print(f"{'removed' if apply else 'would-remove'} {size / 1e6:.0f}MB {folder.relative_to(root)}", flush=True)
        if apply:
            film = next((p for p in folder.parents if (p / "motion.json").is_file()), None)
            if film is not None and not _film_idle(film):         # the film started again while this pass ran: leave its files alone
                continue
            shutil.rmtree(folder, ignore_errors=True)
        total += size
        count += 1
    return {"dirs": count, "bytes": total}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--only", choices=("archive", "scratch"))
    parser.add_argument("--limit-gb", type=float, default=0)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO)
    if args.only != "scratch":
        print("ARCHIVE", archive_all(apply=args.apply, limit_bytes=int(args.limit_gb * 1e9) or None), flush=True)
    if args.only != "archive":
        print("SCRATCH", scratch_all(apply=args.apply), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
