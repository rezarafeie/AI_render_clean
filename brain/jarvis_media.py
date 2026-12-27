"""Jarvis media: character images (generate / edit from a reference picture) and video (MiniMax H3), straight from api.jarvis.you.

Video on Jarvis is an asynchronous job: POST /videos, poll GET /videos/{id}, then download /videos/{id}/content.
Rules this module keeps so a paid job is never paid for twice:
  * A job is submitted once. Its id is written to a small ticket file next to the output, so a restart, a timeout or a lost connection
    resumes polling the same job instead of submitting (and paying for) a new one.
  * Only a "service busy" answer is submitted again (Jarvis says such a request was not charged), a bounded number of times with waits
    in between. Any other refusal (bad input, balance, moderation) is raised at once.
  * Images are a single attempt: a paid generation is never repeated without the caller deciding to.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import time
import uuid
from contextvars import ContextVar
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import httpx

log = logging.getLogger(__name__)

DEFAULT_VIDEO_MODEL = "MINIMAX_H3_AVE"          # 5 s ≈ 41,758 toman on the Jarvis price list (2026-12); 10 s and 15 s are priced too
DEFAULT_IMAGE_MODEL = "gemini-3-1-flash-image"  # generate and edit from a reference; ≈ 4,343 toman a picture
BUSY_CODES = {"provider_busy", "Video.UpstreamBusy"}
FULL_CODE = "Video.TooManyInFlight"             # five videos already in flight on the key: wait for a free slot (up to FULL_LIMIT × FULL_WAIT s)
FULL_WAIT, FULL_LIMIT = 30.0, 40
VIDEO_SECONDS = (5, 10, 15)                     # the lengths H3 is priced for on Jarvis
IMAGE_SIZES = {"9:16": "1024x1792", "16:9": "1792x1024", "1:1": "1024x1024"}
IMAGE_TOMAN, VIDEO_TOMAN_5S = 4_343, 41_758        # what Jarvis charges (2026-12); written on the chat's bill with every picture and clip made

# A run that must only reuse what it already paid for (a resume the person asked to finish without new pictures or clips): nothing new is ordered;
# a video job already submitted (its ticket on disk) is still collected, since it is already paid for.
reuse_only: ContextVar[bool] = ContextVar("jarvis_reuse_only", default=False)


class NotMade(Exception):
    """Reuse-only run and this picture/clip was never made."""


def _bill(route: str, model: str, prompt: str, toman: float, latency: float) -> None:
    """The picture/clip on the chat's bill: one audited call (route image|video) with its real price, charged like every model call."""
    try:
        from brain import lm_gateway as gw
        work = gw.work_context.get() or (None, None)
        rate = float(os.environ.get("TOMAN_PER_USD", "300000"))
        gw._audit({"id": str(uuid.uuid4()), "timestamp": datetime.now(timezone.utc).isoformat(),
                   "user_id": gw.user_context.get(), "job_id": gw.job_context.get(), "conversation_id": gw.conversation_context.get(),
                   "project_kind": work[0], "project_id": work[1], "route": route, "task_id": route,
                   "endpoint": "images/edits" if route == "image" else "video", "requested_model": model, "actual_model": model,
                   "provider": "jarvis", "transport": "jarvis-media", "status": "success", "latency_ms": round(latency * 1000),
                   "input_tokens": None, "output_tokens": None, "cost": round(toman / rate, 4), "cost_toman": toman, "http_status": 200,
                   "retry_count": 0, "fallback_history": [], "error": None, "request_message": str(prompt)[:400],
                   "response_message": "Binary media omitted"})
    except Exception:
        log.exception("could not put the Jarvis %s on the bill", route)


class JarvisMediaError(RuntimeError):
    def __init__(self, message: str, status: int = 0, code: str = "", retryable: bool = False):
        super().__init__(message)
        self.status, self.code, self.retryable = status, code, retryable


# ── configuration ───────────────────────────────────────────────────────────

def video_model() -> str:
    return (os.environ.get("JARVIS_VIDEO_MODEL") or DEFAULT_VIDEO_MODEL).strip()


def image_model() -> str:
    return (os.environ.get("JARVIS_IMAGE_MODEL") or DEFAULT_IMAGE_MODEL).strip()


def _key() -> str:
    from .lm_direct import key_for
    return key_for("jarvis")


def configured() -> bool:
    try:
        return bool(_key())
    except Exception:
        return False


def _base() -> str:
    from .lm_direct import PROVIDERS
    return (os.environ.get("JARVIS_MEDIA_BASE") or PROVIDERS["jarvis"]["base_url"]).rstrip("/")


def _client(timeout: float) -> httpx.Client:
    from .http_ssl import ssl_context
    return httpx.Client(timeout=httpx.Timeout(timeout, connect=15), verify=ssl_context(), follow_redirects=False)


def _headers(extra: Optional[dict] = None) -> dict:
    key = _key()
    if not key:
        raise JarvisMediaError("Jarvis API key is not configured", 503)
    return {"Authorization": f"Bearer {key}", **(extra or {})}


def seconds_for(duration: float) -> int:
    """The nearest priced H3 length that is not shorter than asked for (5, 10 or 15)."""
    for value in VIDEO_SECONDS:
        if duration <= value + 0.5:
            return value
    return VIDEO_SECONDS[-1]


# ── helpers ─────────────────────────────────────────────────────────────────

def _mime(data: bytes) -> str:
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    raise JarvisMediaError("the reference picture must be a JPEG, PNG or WebP file")


def _data_uri(path: Path) -> tuple[str, str]:
    data = Path(path).read_bytes()
    return f"data:{_mime(data)};base64," + base64.b64encode(data).decode(), hashlib.sha256(data).hexdigest()


def _error(response: httpx.Response) -> JarvisMediaError:
    code, message = "", response.text[:300]
    try:
        err = response.json().get("error") or {}
        code, message = str(err.get("code") or ""), str(err.get("message") or message)
    except Exception:
        pass
    return JarvisMediaError(f"Jarvis refused the request (HTTP {response.status_code}{', ' + code if code else ''}): {message}",
                            response.status_code, code, retryable=response.status_code == 429 or code in BUSY_CODES)


def _save_image(response: httpx.Response, output_dir: Path, stem: str) -> Path:
    try:
        item = (response.json().get("data") or [{}])[0]
        raw = item.get("b64_json") or ""
        data = base64.b64decode(raw, validate=True) if raw else b""
    except Exception:
        data = b""
    if len(data) < 2000:
        raise JarvisMediaError("Jarvis did not return a usable picture; nothing was submitted again")
    extension = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}[_mime(data)]
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / f"{stem}_{uuid.uuid4().hex[:10]}{extension}"
    path.write_bytes(data)
    return path


# ── images ──────────────────────────────────────────────────────────────────

def generate_image(prompt: str, output_dir: Path, *, aspect: str = "9:16", model: Optional[str] = None) -> Path:
    if reuse_only.get():
        raise NotMade("reuse-only run: no new picture is made")
    body = {"model": model or image_model(), "prompt": prompt, "size": IMAGE_SIZES.get(aspect, "1024x1024")}
    started = time.monotonic()
    with _client(300) as client:
        response = client.post(f"{_base()}/images/generations", headers=_headers(), json=body)
    if response.status_code >= 300:
        raise _error(response)
    saved = _save_image(response, Path(output_dir), "jarvis_image")
    _bill("image", body["model"], prompt, IMAGE_TOMAN, time.monotonic() - started)
    return saved


def edit_image(reference: Path, prompt: str, output_dir: Path, *, aspect: str = "9:16", model: Optional[str] = None) -> Path:
    """A new picture from a reference one: the character, face and style of the reference stay, the prompt changes the pose and scene."""
    if reuse_only.get():
        raise NotMade("reuse-only run: no new picture is made")
    uri, _ = _data_uri(reference)
    body = {"model": model or image_model(), "prompt": prompt, "image": uri, "size": IMAGE_SIZES.get(aspect, "1024x1024")}
    started = time.monotonic()
    with _client(300) as client:
        response = client.post(f"{_base()}/images/edits", headers=_headers(), json=body)
    if response.status_code >= 300:
        raise _error(response)
    saved = _save_image(response, Path(output_dir), "jarvis_edit")
    _bill("image", body["model"], prompt, IMAGE_TOMAN, time.monotonic() - started)
    return saved


# ── video ───────────────────────────────────────────────────────────────────

def _waits() -> list[float]:
    raw = os.environ.get("JARVIS_VIDEO_BUSY_WAITS", "45,120")
    try:
        return [max(5.0, float(part)) for part in raw.split(",") if part.strip()]
    except ValueError:
        return [45.0, 120.0]


def _poll(video_id: str, limit: float, sleep=time.sleep) -> dict:
    started, failures = time.monotonic(), 0
    while time.monotonic() - started < limit:
        try:
            with _client(60) as client:
                response = client.get(f"{_base()}/videos/{video_id}", headers=_headers())
            failures = 0
        except httpx.HTTPError as exc:
            failures += 1
            if failures >= 20:
                raise JarvisMediaError(f"lost the connection to Jarvis while waiting for the video: {exc}", retryable=True)
            sleep(10)
            continue
        if response.status_code == 404:
            raise JarvisMediaError("Jarvis no longer knows this video job", 404)
        if response.status_code >= 500:
            sleep(10)
            continue
        if response.status_code >= 300:
            raise _error(response)
        state = response.json()
        if state.get("status") in ("completed", "failed"):
            return state
        try:
            pause = min(15.0, max(5.0, int(response.headers.get("openai-poll-after-ms", "5000")) / 1000))
        except ValueError:
            pause = 5.0
        sleep(pause)
    raise JarvisMediaError("the video is still being made; run the same request again to keep waiting for the same job", retryable=True)


def _download(video_id: str, destination: Path) -> None:
    with _client(300) as client:
        response = client.get(f"{_base()}/videos/{video_id}/content", params={"variant": "video"}, headers=_headers(), follow_redirects=True)
    if response.status_code >= 300:
        raise _error(response)
    data = response.content
    if len(data) < 10_000 or data[4:8] != b"ftyp":
        raise JarvisMediaError("Jarvis returned something that is not an MP4 video")
    partial = destination.with_suffix(".part")
    partial.write_bytes(data)
    partial.replace(destination)


def _run_video(body: dict, identity: str, output_dir: Path, sleep=time.sleep) -> Path:
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(identity.encode()).hexdigest()[:16]
    final, ticket = output_dir / f"jarvis_video_{digest}.mp4", output_dir / f".jarvis_video_{digest}.json"
    if final.is_file() and final.stat().st_size > 10_000:
        return final                                        # the same request was already made and paid for
    limit = float(os.environ.get("JARVIS_VIDEO_WAIT_SECONDS", "1500"))
    waits = _waits()
    attempt = 0
    full_waits = 0
    state: dict = {}
    saved = {}
    if ticket.is_file():
        try:
            saved = json.loads(ticket.read_text())
        except (OSError, ValueError):
            saved = {}
        attempt = int(saved.get("attempt") or 0) if saved.get("video_id") else 0     # keep waiting for the job already paid for
    if reuse_only.get() and not saved.get("video_id"):
        raise NotMade("reuse-only run: no new clip is ordered")
    started = time.monotonic()
    while True:
        video_id = saved.get("video_id") if saved.get("attempt") == attempt else None
        if not video_id:
            with _client(120) as client:
                response = client.post(f"{_base()}/videos", headers=_headers({"Idempotency-Key": f"{digest}-{attempt}"}), json=body)
            if response.status_code >= 300:
                problem = _error(response)
                if problem.code == FULL_CODE and full_waits < FULL_LIMIT:
                    # the key's five slots are taken (this film's other scenes, another film): not charged, and not a failure: wait for a slot
                    full_waits += 1
                    sleep(FULL_WAIT)
                    continue
                if problem.retryable and attempt < len(waits):
                    log.warning("Jarvis video service busy (not charged); waiting %.0f s before submit %d", waits[attempt], attempt + 2)
                    sleep(waits[attempt])
                    attempt += 1
                    continue
                raise problem
            video_id = response.json()["id"]
            saved = {"video_id": video_id, "attempt": attempt, "model": body["model"], "submitted": time.time()}
            ticket.write_text(json.dumps(saved))
        state = _poll(video_id, limit, sleep)
        if state.get("status") == "completed":
            break
        error = state.get("error") or {}
        code = str(error.get("code") or "")
        ticket.unlink(missing_ok=True)
        saved = {}
        if code in BUSY_CODES and attempt < len(waits):
            log.warning("Jarvis video job refused as busy (not charged); waiting %.0f s before submit %d", waits[attempt], attempt + 2)
            sleep(waits[attempt])
            attempt += 1
            continue
        raise JarvisMediaError(f"Jarvis could not make the video ({code or 'failed'}): {str(error.get('message') or '')[:200]}",
                               code=code, retryable=code in BUSY_CODES)
    _download(video_id, final)
    ticket.unlink(missing_ok=True)
    seconds = float(body.get("seconds") or 5)
    _bill("video", str(body.get("model")), str(body.get("prompt") or ""), VIDEO_TOMAN_5S * seconds / 5, time.monotonic() - started)
    return final


def image_to_video(image: Path, prompt: str, output_dir: Path, *, seconds: float = 5, aspect: str = "9:16",
                   model: Optional[str] = None, _sleep=time.sleep) -> Path:
    """The picture is the first frame; the prompt says how it moves. Output has its own sound track (H3 always makes one)."""
    uri, image_hash = _data_uri(image)
    length, name = seconds_for(seconds), model or video_model()
    body = {"model": name, "prompt": prompt, "seconds": str(length), "aspect_ratio": aspect, "input_reference": {"image_url": uri}}
    return _run_video(body, f"i2v|{name}|{length}|{aspect}|{image_hash}|{prompt}", output_dir, _sleep)


def text_to_video(prompt: str, output_dir: Path, *, seconds: float = 5, aspect: str = "9:16",
                  model: Optional[str] = None, _sleep=time.sleep) -> Path:
    length, name = seconds_for(seconds), model or video_model()
    body = {"model": name, "prompt": prompt, "seconds": str(length), "aspect_ratio": aspect}
    return _run_video(body, f"t2v|{name}|{length}|{aspect}|{prompt}", output_dir, _sleep)
