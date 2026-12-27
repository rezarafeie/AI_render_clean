"""The speaker cut-outs of the behind-text windows, made on the render cloud (8 vCPU) instead of the loaded 4-core server.

One cloud `person_matte` job per window, all windows at the same time: the window is cut from the graded video LOCALLY into a small clip (the crop, fitted into a
standard cloud size with padding, never stretched), the worker returns a gray matte, and the server turns clip + matte into the same alpha WebM the local u2net path
writes (a few seconds of ffmpeg) and reads the head-top from the matte. A measured 5 s window: ~93 s on the cloud, ~305 s on the loaded server.

The cloud matte is the MediaPipe / HyperFrames one: softer than u2net and it leaves grey patches at the hair and chair, so the matte goes through a contrast curve
(the fog is crushed, the body stays solid). Any failure of a window returns it to the caller, which cuts it out locally as before.
"""
from __future__ import annotations

import contextvars
import logging
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable

log = logging.getLogger(__name__)

LOW, HIGH = 105, 175                 # the matte's contrast curve (0-255): below LOW = background, above HIGH = the person


def available() -> bool:
    try:
        from app.render_cloud import hooks
        return bool(hooks.eligible())
    except Exception:
        return False


def _canvas(w: int, h: int) -> tuple[int, int]:
    return (1080, 1920) if w < h else (1920, 1080) if w > h else (1080, 1080)


def _fit(w: int, h: int, cw: int, ch: int) -> tuple[int, int, int, int]:
    """The rectangle (x, y, w, h) of a w x h picture scaled to fit inside cw x ch, centred; even numbers."""
    scale = min(cw / w, ch / h)
    fw, fh = int(round(w * scale / 2) * 2), int(round(h * scale / 2) * 2)
    return (cw - fw) // 2 // 2 * 2, (ch - fh) // 2 // 2 * 2, fw, fh


def _window(video: Path, job: dict, fps: int, work: Path, should_stop: Callable[[], bool] | None) -> int:
    """Cuts one window out on the cloud; returns the head-top y. Raises on any failure."""
    from app.render_cloud.hooks import person_matte_on_cloud
    x, y, w, h = (int(v) for v in job["crop"])
    w, h = w - w % 2, h - h % 2
    start, dur = float(job["start"]), float(job["duration"])
    cw, ch = _canvas(w, h)
    fx, fy, fw, fh = _fit(w, h, cw, ch)
    clip, matte = work / f"clip{job['n']}.mp4", work / f"matte{job['n']}.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{start:.3f}", "-t", f"{dur:.3f}", "-i", str(video), "-an",
                    "-vf", f"crop={w}:{h}:{x}:{y},scale={fw}:{fh},pad={cw}:{ch}:{fx}:{fy},fps={fps}", "-c:v", "libx264", "-crf", "14", "-preset", "veryfast",
                    "-pix_fmt", "yuv420p", str(clip)], check=True, timeout=600)
    if should_stop and should_stop():
        raise InterruptedError("stopped")
    if not person_matte_on_cloud(str(clip), 0.0, dur, [0, 0, cw, ch], [cw, ch], matte) or not matte.is_file():
        raise RuntimeError("the cloud matte was not made")
    out = Path(job["out"])
    out.parent.mkdir(parents=True, exist_ok=True)
    curve = f"lutyuv=y='clip((val-{LOW})*255/{HIGH - LOW},0,255)'"
    graph = (f"[0:v]crop={fw}:{fh}:{fx}:{fy},scale={w}:{h}[c];[1:v]crop={fw}:{fh}:{fx}:{fy},scale={w}:{h},format=gray,{curve}[a];[c][a]alphamerge,format=yuva420p")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(clip), "-i", str(matte), "-filter_complex", graph,
                    "-c:v", "libvpx-vp9", "-pix_fmt", "yuva420p", "-b:v", "4M", "-auto-alt-ref", "0", "-deadline", "realtime", "-cpu-used", "5", str(out)],
                   check=True, timeout=900, capture_output=True)
    if not out.is_file() or out.stat().st_size < 1000:
        raise RuntimeError("the alpha video was not written")
    return _head_top(matte, fx, fy, fw, fh, w, h, y)


def _head_top(matte: Path, fx: int, fy: int, fw: int, fh: int, w: int, h: int, y: int) -> int:
    """The source y of the top of the person's head: the median over the window of the first row (every 4th row) whose matte is solid."""
    import numpy as np
    sw, sh = max(2, w // 4), max(2, h // 4)
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(matte), "-vf", f"crop={fw}:{fh}:{fx}:{fy},scale={sw}:{sh},format=gray", "-f", "rawvideo", "-"],
                         capture_output=True, timeout=300).stdout
    frames = len(raw) // (sw * sh)
    tops = []
    for k in range(frames):
        frame = np.frombuffer(raw, dtype=np.uint8, count=sw * sh, offset=k * sw * sh).reshape(sh, sw)
        rows = (frame > 128).any(axis=1)
        if rows.any():
            tops.append(y + int(rows.argmax()) * 4)
    if not tops:
        raise RuntimeError("no person in the cloud matte")
    tops.sort()
    return tops[len(tops) // 2]


def run_windows(video: Path, windows: list[dict], work: Path, *, fps: int = 30, should_stop: Callable[[], bool] | None = None,
                on_done: Callable[[int, int], None] | None = None) -> tuple[dict[int, int], dict[int, str]]:
    """Cuts every window out on the cloud at the same time. Returns ({n: head-top y}, {n: why it failed}); the failed ones are for the local path."""
    work.mkdir(parents=True, exist_ok=True)
    tops: dict[int, int] = {}
    failed: dict[int, str] = {}
    with tempfile.TemporaryDirectory(dir=str(work), prefix="cloudseg-") as tmp, ThreadPoolExecutor(max_workers=min(3, max(1, len(windows)))) as pool:
        futures = {}
        for job in windows:
            context = contextvars.copy_context()                 # the cloud identity (user, job, cancel) is a context variable
            futures[pool.submit(context.run, _window, video, job, fps, Path(tmp), should_stop)] = job["n"]
        done = 0
        for future in list(futures):
            n = futures[future]
            try:
                tops[n] = future.result()
            except InterruptedError:
                raise
            except Exception as exc:
                log.warning("cloud cut-out of window %s failed: %s", n, str(exc)[:300])
                failed[n] = str(exc)[:200]
            done += 1
            if on_done:
                on_done(done, len(windows))
    return tops, failed
