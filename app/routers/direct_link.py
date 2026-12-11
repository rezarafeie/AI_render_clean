"""DirectGPT link (direct.rafiei.co): publish a finished EditorGPT video on the person's Instagram page, with a smart comment / DM, from the editor.

The account link is OAuth 2 authorization code (docs: DirectGPT «مستند اتصال ادیتور جی‌پی‌تی به دایرکت جی‌پی‌تی»):
    POST /integrations/direct/start      {return_to}            -> {url}  the browser goes to DirectGPT's consent page; `state` is kept here (Redis, 10 min)
    POST /integrations/direct/complete   {code, state, error}   the SPA page /integrations/direct/callback hands the code over; the token is exchanged
                                                                 server to server and stored encrypted next to the person
    GET  /integrations/direct/status                             connected?, workspace, pages, flows (DirectGPT /link/v1/me)
    DELETE /integrations/direct/link                             unlink here and at DirectGPT
Publishing (the video is one of the person's outputs: a project render, a motion film version, or a Pro attachment):
    POST /integrations/direct/suggest    {source}               AI caption / keyword / DM / promise from what the chat made
    POST /integrations/direct/handoff    {source, ...}          DirectGPT opens its own publish page filled in (returns open_url)
    POST /integrations/direct/posts      {source, ...}          one-click publish (+ smart comment / DM) in the background
    GET  /integrations/direct/jobs/{kind}/{id}                  status of a handoff / post
    GET  /integrations/direct/media/{ticket}.mp4                 the signed, public HTTPS video URL DirectGPT downloads (6 hours; no sign-in)

Secrets (DIRECT_CLIENT_SECRET, the dlk_ tokens) never reach the browser or a log line; DirectGPT's own Persian `message` is shown on errors.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import os
import re
import secrets
from pathlib import Path
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app.config import settings

log = logging.getLogger("direct_link")
router = APIRouter(prefix="/integrations/direct", tags=["direct-link"])

PREFIX = "editorgpt:direct:"
STATE_TTL = 600
MEDIA_TTL = 6 * 3600
MAX_BYTES = 300 * 1024 * 1024
_TABLE_READY = False


def _cfg() -> dict:
    return {"base": (os.environ.get("DIRECT_BASE_URL") or "https://direct.rafiei.co").rstrip("/"),
            "client_id": os.environ.get("DIRECT_CLIENT_ID") or "", "secret": os.environ.get("DIRECT_CLIENT_SECRET") or "",
            "redirect": os.environ.get("DIRECT_REDIRECT_URI") or ""}


def configured() -> bool:
    c = _cfg()
    return bool(c["client_id"] and c["secret"] and c["redirect"])


def _public_base() -> str:
    return (os.environ.get("EDITOR_TELEGRAM_STUDIO_URL") or "https://editor.rafiei.co").rstrip("/") + "/api"


def _user(request: Request) -> str:
    from app.routers.studio import _user as studio_user
    return studio_user(request)


# ── token storage (encrypted) ───────────────────────────────────────────────

def _fernet():
    from cryptography.fernet import Fernet
    seed = (os.environ.get("DIRECT_TOKEN_KEY") or settings.JWT_SECRET or "").encode()
    if not seed:
        raise HTTPException(503, "اتصال به دایرکت جی‌پی‌تی روی این سرور تنظیم نشده است.")
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(b"editorgpt-direct-link:" + seed).digest()))


async def _db():
    global _TABLE_READY
    from sqlalchemy import text
    from app.database import AsyncSessionLocal
    if AsyncSessionLocal is None:
        raise HTTPException(503, "پایگاه داده در دسترس نیست.")
    session = AsyncSessionLocal()
    if not _TABLE_READY:
        await session.execute(text("""CREATE TABLE IF NOT EXISTS direct_links (
            user_key VARCHAR(64) PRIMARY KEY, token_enc TEXT NOT NULL, workspace_id VARCHAR(64), workspace_name VARCHAR(255),
            user_name VARCHAR(255), created_at TIMESTAMPTZ NOT NULL DEFAULT now())"""))
        await session.commit()
        _TABLE_READY = True
    return session


async def _link(user: str) -> dict | None:
    from sqlalchemy import text
    session = await _db()
    try:
        row = (await session.execute(text("SELECT token_enc, workspace_id, workspace_name, user_name FROM direct_links WHERE user_key=:u"), {"u": user})).first()
    finally:
        await session.close()
    if not row:
        return None
    try:
        token = _fernet().decrypt(row[0].encode()).decode()
    except Exception:
        return None
    return {"token": token, "workspace": {"id": row[1], "name": row[2]}, "user": {"name": row[3]}}


async def _save_link(user: str, token: str, workspace: dict, person: dict) -> None:
    from sqlalchemy import text
    session = await _db()
    try:
        await session.execute(text("""INSERT INTO direct_links (user_key, token_enc, workspace_id, workspace_name, user_name, created_at)
            VALUES (:u, :t, :wi, :wn, :un, now())
            ON CONFLICT (user_key) DO UPDATE SET token_enc=:t, workspace_id=:wi, workspace_name=:wn, user_name=:un, created_at=now()"""),
                              {"u": user, "t": _fernet().encrypt(token.encode()).decode(), "wi": str(workspace.get("id") or "")[:64],
                               "wn": str(workspace.get("name") or "")[:255], "un": str(person.get("name") or "")[:255]})
        await session.commit()
    finally:
        await session.close()


async def _drop_link(user: str) -> None:
    from sqlalchemy import text
    session = await _db()
    try:
        await session.execute(text("DELETE FROM direct_links WHERE user_key=:u"), {"u": user})
        await session.commit()
    finally:
        await session.close()


async def _redis():
    from redis.asyncio import from_url
    if not settings.REDIS_URL:
        raise HTTPException(503, "سرویس موقتاً در دسترس نیست.")
    return from_url(settings.REDIS_URL, decode_responses=True)


# ── calls to DirectGPT ──────────────────────────────────────────────────────

def _fail(response: httpx.Response, fallback: str) -> HTTPException:
    try:
        body = response.json()
    except Exception:
        body = {}
    code = str(body.get("error") or "") if isinstance(body, dict) else ""
    message = str(body.get("message") or "") if isinstance(body, dict) else ""
    status = response.status_code
    if status >= 500:
        message = message or "دایرکت جی‌پی‌تی موقتاً پاسخ نمی‌دهد؛ کمی بعد دوباره امتحان کنید."
    return HTTPException(status if status in (400, 401, 404, 409, 429) else 502, {"error": code or "direct_error", "message": message or fallback})


async def _call(user: str, method: str, path: str, *, json_body: dict | None = None, headers: dict | None = None,
                fallback: str = "درخواست به دایرکت جی‌پی‌تی انجام نشد.") -> dict:
    link = await _link(user)
    if not link:
        raise HTTPException(401, {"error": "not_linked", "message": "حساب شما به دایرکت جی‌پی‌تی وصل نیست."})
    async with httpx.AsyncClient(timeout=30) as client:
        try:
            response = await client.request(method, _cfg()["base"] + path, json=json_body,
                                            headers={"Authorization": "Bearer " + link["token"], **(headers or {})})
        except httpx.HTTPError:
            raise HTTPException(502, {"error": "unreachable", "message": "دایرکت جی‌پی‌تی در دسترس نیست؛ کمی بعد دوباره امتحان کنید."})
    if response.status_code == 401:
        await _drop_link(user)                       # unlinked at DirectGPT (link_revoked) or a dead token: show «اتصال دوباره»
        raise _fail(response, "اتصال به دایرکت جی‌پی‌تی قطع شده است؛ دوباره وصل شوید.")
    if response.status_code >= 300:
        raise _fail(response, fallback)
    try:
        return response.json() if response.content else {}
    except Exception:
        return {}


# ── account link ────────────────────────────────────────────────────────────

class Start(BaseModel):
    return_to: str = "/settings"


class Complete(BaseModel):
    code: str = ""
    state: str = ""
    error: str = ""


@router.post("/start")
async def start(request: Request, body: Start):
    user = _user(request)
    if not configured():
        raise HTTPException(503, "اتصال به دایرکت جی‌پی‌تی روی این سرور تنظیم نشده است.")
    back = body.return_to if body.return_to.startswith("/") and not body.return_to.startswith("//") else "/settings"
    state = secrets.token_urlsafe(32)
    db = await _redis()
    try:
        await db.set(PREFIX + "state:" + state, json.dumps({"user": user, "return_to": back[:500]}), ex=STATE_TTL)
    finally:
        await db.aclose()
    c = _cfg()
    return {"url": c["base"] + "/app/link/editor?" + urlencode({"client_id": c["client_id"], "redirect_uri": c["redirect"], "state": state})}


@router.post("/complete")
async def complete(request: Request, body: Complete):
    user = _user(request)
    db = await _redis()
    try:
        raw = await db.getdel(PREFIX + "state:" + body.state) if body.state and len(body.state) <= 100 else None
    finally:
        await db.aclose()
    saved = json.loads(raw) if raw else None
    if not saved or saved.get("user") != user:
        raise HTTPException(400, {"error": "bad_state", "message": "این درخواست اتصال معتبر نیست یا منقضی شده؛ دوباره از تنظیمات وصل شوید."})
    back = saved.get("return_to") or "/settings"
    if body.error:
        return {"connected": False, "cancelled": body.error == "access_denied", "return_to": back,
                "message": "اتصال لغو شد." if body.error == "access_denied" else "اتصال انجام نشد."}
    c = _cfg()
    account = str(getattr(request.state.user, "email", "") or getattr(request.state.user, "phone", "") or user)
    async with httpx.AsyncClient(timeout=30) as client:
        try:
            response = await client.post(c["base"] + "/link/oauth/token", json={
                "grant_type": "authorization_code", "code": body.code, "redirect_uri": c["redirect"],
                "client_id": c["client_id"], "client_secret": c["secret"], "account": account[:200]})
        except httpx.HTTPError:
            raise HTTPException(502, {"error": "unreachable", "message": "دایرکت جی‌پی‌تی در دسترس نیست؛ کمی بعد دوباره امتحان کنید."})
    if response.status_code != 200:
        raise _fail(response, "گرفتن مجوز از دایرکت جی‌پی‌تی انجام نشد؛ دوباره وصل شوید.")
    value = response.json()
    token = str(value.get("access_token") or "")
    if not token.startswith("dlk_"):
        raise HTTPException(502, {"error": "bad_token", "message": "پاسخ دایرکت جی‌پی‌تی معتبر نبود؛ دوباره وصل شوید."})
    workspace = value.get("workspace") or {}
    await _save_link(user, token, workspace, value.get("user") or {})
    log.info("direct link: user %s linked to workspace %s", user, workspace.get("id"))
    return {"connected": True, "workspace": {"id": workspace.get("id"), "name": workspace.get("name")}, "return_to": back}


@router.get("/status")
async def status(request: Request):
    user = _user(request)
    if not configured():
        return {"configured": False, "connected": False}
    link = await _link(user)
    if not link:
        return {"configured": True, "connected": False}
    try:
        me = await _call(user, "GET", "/link/v1/me")
    except HTTPException as exc:
        if exc.status_code == 401:
            return {"configured": True, "connected": False, "revoked": True}
        return {"configured": True, "connected": True, "workspace": link["workspace"], "user": link["user"], "pages": [], "flows": [],
                "warning": (exc.detail or {}).get("message") if isinstance(exc.detail, dict) else None}
    pages = [{k: p.get(k) for k in ("id", "name", "username", "avatar")} for p in (me.get("pages") or []) if isinstance(p, dict)]
    flows = [{"id": f.get("id"), "name": f.get("name")} for f in (me.get("flows") or []) if isinstance(f, dict)]
    return {"configured": True, "connected": True, "workspace": me.get("workspace") or link["workspace"], "user": me.get("user") or link["user"],
            "pages": pages, "flows": flows}


@router.delete("/link")
async def unlink(request: Request):
    user = _user(request)
    try:
        await _call(user, "DELETE", "/link/v1/link")
    except HTTPException as exc:
        if exc.status_code not in (401, 404):
            log.warning("direct unlink at DirectGPT failed: %s", exc.status_code)
    await _drop_link(user)
    return {"connected": False}


# ── the video ───────────────────────────────────────────────────────────────

class Source(BaseModel):
    project_id: str | None = None
    motion_id: str | None = None
    version: int | None = None
    conversation_id: str | None = None
    attachment_id: str | None = None


async def _resolve(user: str, source: Source) -> tuple[Path, str, str]:
    """(local video file, title, conversation id) of one of the person's own outputs."""
    from app import media_archive, telegram_outputs
    from app.studio_store import repo
    found, cid = None, source.conversation_id or ""
    try:
        if source.project_id:
            project = await repo.get_project(source.project_id, user)
            cid = project["conversation_id"]
            found = await telegram_outputs._output(cid, user, "render.completed", {"project_id": source.project_id})
        elif source.motion_id:
            found = await telegram_outputs._output(cid, user, "motion.completed", {"motion_id": source.motion_id, "version": source.version or 0})
            if not cid:
                from app import motion_graphic
                cid = str(motion_graphic.load(motion_graphic.locate(source.motion_id, user)).get("conversation_id") or "")
        elif source.attachment_id and source.conversation_id:
            found = await telegram_outputs._output(source.conversation_id, user, "pro.output", {"attachment_id": source.attachment_id})
    except (KeyError, FileNotFoundError, ValueError):
        found = None
    if not found:
        raise HTTPException(404, {"error": "no_video", "message": "ویدیوی نهایی این کار پیدا نشد."})
    path, title = found
    local = await asyncio.to_thread(media_archive.materialize, Path(path), user)
    if not local.is_file():
        raise HTTPException(404, {"error": "no_video", "message": "فایل ویدیو در دسترس نیست."})
    if local.stat().st_size > MAX_BYTES:
        raise HTTPException(400, {"error": "too_large", "message": "حجم ویدیو بیشتر از ۳۰۰ مگابایت است و دایرکت جی‌پی‌تی آن را نمی‌پذیرد."})
    return local, title, cid


async def _signed_url(path: Path, user: str) -> str:
    ticket = secrets.token_urlsafe(32)
    db = await _redis()
    try:
        await db.set(PREFIX + "media:" + hashlib.sha256(ticket.encode()).hexdigest(), json.dumps([str(path), user]), ex=MEDIA_TTL)
    finally:
        await db.aclose()
    return f"{_public_base()}/integrations/direct/media/{ticket}.mp4"


@router.api_route("/media/{name}", methods=["GET", "HEAD"])
async def media(name: str):
    """The video DirectGPT downloads: a signed public link (no sign-in), served from this server's disk."""
    match = re.fullmatch(r"([A-Za-z0-9_-]{43})\.mp4", name)
    if not match:
        raise HTTPException(404)
    db = await _redis()
    try:
        raw = await db.get(PREFIX + "media:" + hashlib.sha256(match.group(1).encode()).hexdigest())
    finally:
        await db.aclose()
    if not raw:
        raise HTTPException(404)
    path, user = json.loads(raw)
    from app import media_archive
    file = await asyncio.to_thread(media_archive.materialize, Path(path), user)      # the media sweeper may have archived it since
    if not file.is_file():
        raise HTTPException(404)
    return FileResponse(file, media_type="video/mp4", headers={"Cache-Control": "private, no-store", "Referrer-Policy": "no-referrer"})


# ── AI suggestion ───────────────────────────────────────────────────────────

SUGGEST = """You write the Instagram post for a video that EditorGPT just made, for an Iranian creator or business, in Persian.
From what the chat asked for and made, write:
- title: 3-7 word name of the video (Persian), at most 100 characters.
- caption: a natural, engaging Instagram caption in Persian, 2-6 short lines, a clear call to comment the keyword when a free resource fits,
  then 3-6 relevant Persian hashtags on the last line. At most 1500 characters. No made-up facts, prices or promises the chat did not give.
- keyword: ONE short Persian word (no spaces, at most 20 characters) people comment to get the DM, tied to the video's topic.
- promise: what they get in the DM, 2-5 words (Persian), at most 60 characters, e.g. «چک‌لیست تدوین».
- message: the DM they receive, Persian, warm, 1-3 short lines, may start with «سلام {{first_name}}», at most 400 characters.
- public_replies: 2 or 3 short public replies under the comment (Persian, with one emoji each), e.g. «دایرکتت رو چک کن 🌸».
Return JSON {"title": "", "caption": "", "keyword": "", "promise": "", "message": "", "public_replies": []}."""


async def _context(user: str, cid: str, title: str) -> str:
    from app.studio_store import repo
    parts = [f"Video title: {title}"] if title else []
    if cid:
        try:
            conversation = await repo.get_conversation(cid, user)
            parts.append("Chat title: " + str(conversation.get("title") or ""))
            messages = conversation.get("messages") or []
            asks = [m["content"] for m in messages if m.get("role") == "user" and m.get("content")][-4:]
            said = [m["content"] for m in messages if m.get("role") == "assistant" and m.get("content")][-2:]
            parts += ["The person asked: " + a[:1200] for a in asks] + ["EditorGPT replied: " + s[:800] for s in said]
        except Exception:
            pass
    return "\n\n".join(parts) or "A short video made with EditorGPT."


class Suggest(BaseModel):
    source: Source


@router.post("/suggest")
async def suggest(request: Request, body: Suggest):
    user = _user(request)
    _, title, cid = await _resolve(user, body.source)
    from brain.llm import gateway_json
    try:
        result, _ = await asyncio.to_thread(gateway_json, SUGGEST, await _context(user, cid, title), "engine_advisor", 1500)
    except Exception:
        log.warning("direct suggestion failed", exc_info=True)
        result = {}
    result = result if isinstance(result, dict) else {}
    keyword = re.sub(r"\s+", "", str(result.get("keyword") or ""))[:40]
    return {"title": str(result.get("title") or title or "")[:120], "caption": str(result.get("caption") or "")[:2200], "keyword": keyword,
            "promise": str(result.get("promise") or "")[:80], "message": str(result.get("message") or "")[:1000],
            "public_replies": [str(r)[:200] for r in (result.get("public_replies") or []) if str(r).strip()][:5]}


# ── publishing ──────────────────────────────────────────────────────────────

class SmartDM(BaseModel):
    keyword: str = Field("", max_length=40)
    message: str = Field("", max_length=1000)
    message2: str = Field("", max_length=1000)
    promise: str = Field("", max_length=80)
    public_replies: list[str] = []
    follow_gate: bool = False
    button: dict | None = None


class Handoff(BaseModel):
    source: Source
    content_type: str = "reel"
    title: str = Field("", max_length=120)
    caption: str = Field("", max_length=2200)
    inbox_id: str | None = None
    suggestion: SmartDM | None = None


class Post(BaseModel):
    source: Source
    inbox_id: str | None = None
    content_type: str = "reel"
    title: str = Field("", max_length=120)
    caption: str = Field("", max_length=2200)
    publish_at: str | None = None
    smart_dm: SmartDM | None = None


def _dm(value: SmartDM | None, *, full: bool) -> dict | None:
    if not value or not value.keyword.strip():
        return None
    out = {"keyword": re.sub(r"\s+", "", value.keyword)[:40], "message": value.message.strip()[:1000],
           "public_replies": [r.strip()[:200] for r in value.public_replies if r.strip()][:5], "follow_gate": bool(value.follow_gate)}
    if full:
        if value.message2.strip(): out["message2"] = value.message2.strip()[:1000]
        if value.promise.strip(): out["promise"] = value.promise.strip()[:80]
        button = value.button or {}
        label = str(button.get("label") or "").strip()[:20]
        if button.get("type") == "link" and str(button.get("url") or "").startswith("https://") and label:
            out["button"] = {"type": "link", "url": str(button["url"])[:1000], "label": label}
        elif button.get("type") == "flow" and button.get("flow_id") and label:
            out["button"] = {"type": "flow", "flow_id": str(button["flow_id"]), "label": label}
    return out


def _key(kind: str, path: Path, *extra: str) -> str:
    stat = path.stat()
    return f"editorgpt-{kind}-" + hashlib.sha256("|".join([str(path), str(stat.st_size), str(stat.st_mtime_ns), *extra]).encode()).hexdigest()[:40]


def _job_view(value: dict) -> dict:
    keep = ("id", "kind", "status", "progress", "note", "error", "post_id", "permalink", "direct_url", "open_url", "smart_dm", "created_at", "updated_at")
    return {k: value.get(k) for k in keep if k in value}


@router.post("/handoff")
async def handoff(request: Request, body: Handoff):
    user = _user(request)
    path, title, _ = await _resolve(user, body.source)
    payload: dict = {"video_url": await _signed_url(path, user), "content_type": "story" if body.content_type == "story" else "reel",
                     "title": (body.title or title or "")[:120]}
    if body.caption.strip(): payload["caption"] = body.caption.strip()[:2200]
    if body.inbox_id: payload["inbox_id"] = str(body.inbox_id)
    suggestion = _dm(body.suggestion, full=False)
    if suggestion and payload["content_type"] == "reel": payload["suggestion"] = suggestion
    value = await _call(user, "POST", "/link/v1/handoffs", json_body=payload, headers={"Idempotency-Key": _key("handoff", path, body.caption, body.inbox_id or "")},
                        fallback="فرستادن ویدیو به دایرکت جی‌پی‌تی انجام نشد.")
    log.info("direct handoff: user %s -> %s", user, value.get("id"))
    return _job_view(value)


@router.post("/posts")
async def publish(request: Request, body: Post):
    user = _user(request)
    path, title, _ = await _resolve(user, body.source)
    story = body.content_type == "story"
    payload: dict = {"video_url": await _signed_url(path, user), "content_type": "story" if story else "reel", "title": (body.title or title or "")[:120]}
    if body.inbox_id: payload["inbox_id"] = str(body.inbox_id)
    if body.caption.strip() and not story: payload["caption"] = body.caption.strip()[:2200]
    if body.publish_at: payload["publish_at"] = body.publish_at
    smart = None if story else _dm(body.smart_dm, full=True)
    if smart: payload["smart_dm"] = smart
    key = _key("post", path, body.inbox_id or "", body.publish_at or "", body.caption, json.dumps(smart or {}, sort_keys=True, ensure_ascii=False))
    value = await _call(user, "POST", "/link/v1/posts", json_body=payload, headers={"Idempotency-Key": key}, fallback="انتشار در دایرکت جی‌پی‌تی شروع نشد.")
    log.info("direct post: user %s -> %s", user, value.get("id"))
    return _job_view(value)


@router.get("/jobs/{kind}/{job_id}")
async def job(request: Request, kind: str, job_id: str):
    user = _user(request)
    if kind not in ("posts", "handoffs") or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", job_id):
        raise HTTPException(404)
    return _job_view(await _call(user, "GET", f"/link/v1/{kind}/{job_id}"))
