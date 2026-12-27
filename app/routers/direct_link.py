"""DirectGPT link (direct.rafiei.co): publish a finished EditorGPT video on the person's Instagram page, with a smart comment / DM, from the editor.

The account link is OAuth 2 authorization code (docs: DirectGPT «مستند اتصال ادیتور جی‌پی‌تی به دایرکت جی‌پی‌تی»):
    POST /integrations/direct/start      {return_to}            -> {url}  the browser goes to DirectGPT's consent page; `state` is kept here (Redis, 10 min)
    POST /integrations/direct/complete   {code, state, error}   the SPA page /integrations/direct/callback hands the code over; the token is exchanged
                                                                 server to server and stored encrypted next to the person
    GET  /integrations/direct/status                             connected?, workspace, pages, flows (DirectGPT /link/v1/me)
    DELETE /integrations/direct/link                             unlink here and at DirectGPT
Publishing (the video is one of the person's outputs: a project render, a motion film version, or a Pro attachment):
    POST /integrations/direct/suggest    {source}               AI caption / keyword / DM / promise (quick publish only; a handoff sends `video`)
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

SUGGEST = """You write the Instagram post for a video that EditorGPT just made, for an Iranian creator or business, in Persian. You also decide whether
a «comment a keyword → get a DM» automation fits, and if it does you write it. DirectGPT runs that automation: whoever comments the keyword (or sends it
by DM) gets your message. Follow these rules exactly.

TONE AND WRITING (everything you write)
- One tone everywhere: polite conversational Persian («می‌خوای»، «رو»، «برات»). Never mix in formal forms («است»، «چیست»، «می‌مانی»).
- Correct half-spaces (ZWNJ): «می‌شوی»، «منظم‌تری»، «پیام‌هات»، «کسب‌وکار».
- At most one emoji per sentence and at most 4 in a whole text.

CAPTION
1. Line 1 is the hook: one sentence that makes the viewer stop.
2. One or two lines of real value from the video's subject. NEVER talk about how the video was made (no «موشن‌گرافی»، «نریشن»، «با صدای خودم»،
   «خلاقانه»), no self-praise.
3. When there is a smart DM: exactly ONE call to action on its own line, saying exactly what they get:
   «برای [the exact thing], کلمهٔ «[keyword]» رو کامنت کن تا برات دایرکت کنم 👇». No «نظرت چیه؟» / «برامون بنویس» anywhere in the caption.
   When there is no smart DM: you may end with one short question that invites comments.
4. Last line: 3 to 6 hashtags about the AUDIENCE and topic, never about production technique (no #موشن_گرافی، #تدوین_ویدیو unless the topic is editing).
5. At most 1500 characters. No facts, prices, offers or links the material does not give.

SMART DM — make one whenever the topic allows a useful gift (almost every educational, business, health, money, skill or how-to video does)
- Promise only what you deliver: the full content INSIDE the message, or a link button. The content is a practical next step for this video's
  viewer: a checklist, 3-7 concrete tips, a short plan, a comparison table or a formula on the video's subject. It may use sound, widely known
  practical knowledge on that subject (e.g. for a video about Fiverr's story: «۵ نکته برای ساختن اولین پکیج جذاب در فایور»), but no made-up
  statistics, prices, names or claims about a brand.
- A link button ONLY with a real https URL that appears in the material below. Never invent a URL.
- Set "smart": false (and leave keyword, promise, message, public_replies empty) only when no honest, useful gift fits — pure entertainment,
  a personal moment, or a brand announcement with nothing to hand over.
- keyword: ONE word, no space, no half-space (ZWNJ), no punctuation or emoji, 2 to 8 letters, tied to the topic and easy to type («نظم»، «کالری»،
  «پرداخت»، «برنامه»). Not vague («مرز»، «بله») and not a word people write anyway («عالی»، «مرسی»، «لایک»). It must appear in the caption
  exactly as «keyword».
- promise: a short exact phrase of what they get, e.g. «چک‌لیست ۵ مرحله‌ای پرداخت بین‌المللی» (at most 70 characters).
- message: starts with «سلام {{first_name}} 👋», then straight to it: «اینم [promise] که گفتم:», a blank line, then the content — every list item on
  its OWN line (\n), at most 7 items — then one next step (a short question that opens a conversation, or the link button). Never «ممنون که کامنت
  گذاشتی» or anything assuming they commented (they may have sent the word by DM). At most 900 characters.
- message2: empty unless there is a genuinely different related follow-up offer for a few hours later.
- button: null, or {"type": "link", "label": "<at most 20 characters>", "url": "<a real https URL from the material>"}.
- public_replies: 3 to 5 public replies under the comment, completely different in structure (not the same sentence with another emoji), each
  pointing at the video's topic, no links or numbers, e.g. for «کالری»: «فرستادم 🥗 جدول مقایسه تو دایرکتته» / «رفت برات! ردیف آخر جدول رو
  حتماً ببین» / «دایرکت رو باز کن، ۵ تا جایگزین منتظرته».
- follow_gate: true for a valuable gift (a full table, a plan, a PDF, a discount code), false for a simple informational answer.

Return JSON {"title": "<3-7 word Persian name of the video>", "caption": "", "smart": true|false, "keyword": "", "promise": "", "message": "",
"message2": "", "button": null, "public_replies": [], "follow_gate": false}."""

ZWNJ = "‌"


def _spoken(video: Path) -> str:
    """What the video actually says: the motion film's summary and narration lines, or the talking reel's transcript (found next to the output)."""
    for folder in list(video.parents)[:5]:
        try:
            film = folder / "claude_motion.json"
            if film.is_file():
                direction = json.loads(film.read_text(encoding="utf-8")).get("direction") or {}
                lines = [str(b.get("line") or "") for b in (direction.get("beats") or []) if isinstance(b, dict)]
                return ("Summary: " + str(direction.get("summary") or "") + "\nNarration:\n" + "\n".join(l for l in lines if l))[:5000]
            transcript = folder / "transcript.json"
            if transcript.is_file():
                value = json.loads(transcript.read_text(encoding="utf-8"))
                text = " ".join(str(x.get("text") or "") for x in (value.get("sentences") or value.get("segments") or []) if isinstance(x, dict)) \
                    or str(value.get("text") or "")
                if text.strip():
                    return "What the speaker says:\n" + text[:5000]
        except Exception:
            continue
    return ""


async def _context(user: str, cid: str, title: str, video: Path) -> str:
    from app.studio_store import repo
    parts = [f"Video title: {title}"] if title else []
    spoken = await asyncio.to_thread(_spoken, video)
    if spoken:
        parts.append(spoken)
    if cid:
        try:
            conversation = await repo.get_conversation(cid, user)
            parts.append("Chat title: " + str(conversation.get("title") or ""))
            messages = conversation.get("messages") or []
            asks = [m["content"] for m in messages if m.get("role") == "user" and m.get("content")][-4:]
            parts += ["The person asked: " + a[:1500] for a in asks]
        except Exception:
            pass
    return "\n\n".join(parts) or "A short video made with EditorGPT."


def _trace(record: dict) -> None:
    """One JSON line per writer run / handoff / post in <JOBS_DIR>/direct_link/trace.jsonl, so a handoff can be traced back to the caption, the
    suggestion and every checklist round that produced it (no tokens or keys here)."""
    try:
        import datetime
        folder = Path(settings.JOBS_DIR) / "direct_link"
        folder.mkdir(parents=True, exist_ok=True)
        with (folder / "trace.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"at": datetime.datetime.now(datetime.timezone.utc).isoformat(), **record}, ensure_ascii=False) + "\n")
    except Exception:
        log.warning("direct trace not written", exc_info=True)


def _film_title(video: Path) -> str:
    for folder in list(video.parents)[:5]:
        film = folder / "claude_motion.json"
        if film.is_file():
            try:
                return str((json.loads(film.read_text(encoding="utf-8")).get("direction") or {}).get("title") or "").strip("«» ")
            except Exception:
                return ""
    return ""


_COMMON = {"عالی", "مرسی", "لایک", "بله", "آره", "ممنون", "خوب", "مرز"}


def _check(v: dict) -> tuple[dict, list[str]]:
    """Normalize the suggestion and list what breaks the rules (the guide's pre-send checklist)."""
    problems: list[str] = []
    caption = str(v.get("caption") or "").strip()
    if not v.get("smart"):
        return {**v, "caption": caption, "keyword": "", "promise": "", "message": "", "message2": "", "button": None, "public_replies": []}, problems
    raw = str(v.get("keyword") or "").strip()
    keyword = re.sub(r"[\s‌‍«»\"'.,،!؟?#:;()\-_]", "", raw)
    if raw and raw != keyword and f"«{raw}»" in caption:
        caption = caption.replace(f"«{raw}»", f"«{keyword}»")          # «بدون‌مرز» in the caption, بدونمرز as the word: make them one
    letters = re.sub(r"[^\w]", "", keyword)
    if not (2 <= len(letters) <= 8) or len(letters) != len(keyword):
        problems.append("keyword must be one word of 2-8 letters with no space, half-space, punctuation or emoji")
    if keyword in _COMMON:
        problems.append(f"keyword «{keyword}» is vague or a word people comment anyway; choose a topic word")
    if f"«{keyword}»" not in caption:
        problems.append(f"the caption must contain the keyword exactly as «{keyword}» in its one call to action")
    if len(re.findall(r"کامنت کن", caption)) > 1:
        problems.append("the caption has more than one call to action")
    if re.search(r"نظرت(ون)? چیه|نظر تو چیست|برامون بنویس|برای ما بنویس", caption):
        problems.append("remove «نظرت چیه / برامون بنویس»: only the keyword call to action")
    message = str(v.get("message") or "").strip()
    promise = str(v.get("promise") or "").strip()
    button = v.get("button") if isinstance(v.get("button"), dict) else None
    if button and not (str(button.get("url") or "").startswith("https://") and str(button.get("label") or "").strip()):
        button = None
    if not promise:
        problems.append("promise is empty")
    if len(message) > 900:
        problems.append("message is longer than 900 characters")
    if re.search(r"کامنت (گذاشتی|گذاشتید|کردی)|ممنون که کامنت", message):
        problems.append("the message must not assume they commented (they may have sent the word by DM)")
    body = [l for l in message.splitlines() if l.strip()]
    if not button and len(body) < 4:
        problems.append("the message must deliver the promised content itself (list items, each on its own line) or carry a real link button")
    if any(sum(l.count(m) for m in ("✅", "✓", "•", "☑")) > 1 for l in body):
        problems.append("every list item on its own line")
    replies = [str(r).strip() for r in (v.get("public_replies") or []) if str(r).strip()]
    stems = {re.sub(r"[^\w\s]", "", r).replace(ZWNJ, "").strip() for r in replies}
    if len(replies) < 3 or len(stems) < len(replies):
        problems.append("public_replies needs 3-5 replies that differ in structure")
    out = {**v, "caption": caption, "keyword": keyword, "promise": promise[:80], "message": message[:1000],
           "message2": str(v.get("message2") or "").strip()[:1000], "button": button, "public_replies": replies[:5], "follow_gate": bool(v.get("follow_gate"))}
    return out, problems


class Suggest(BaseModel):
    source: Source


@router.post("/suggest")
async def suggest(request: Request, body: Suggest):
    """Caption + smart comment / DM, written by the rules of DirectGPT's guide and checked before it is returned: a suggestion that still breaks a
    rule after two corrections drops its smart DM (a caption alone is better than a DM that promises nothing)."""
    user = _user(request)
    video, title, cid = await _resolve(user, body.source)
    title = title or _film_title(video)
    from brain.llm import gateway_json
    context = await _context(user, cid, title, video)
    sid = secrets.token_urlsafe(12)
    rounds: list[dict] = []
    value, problems, answered = {}, ["no answer"], False
    for attempt in range(3):
        prompt = context if attempt == 0 else (context + "\n\nYOUR PREVIOUS ANSWER:\n" + json.dumps(value, ensure_ascii=False)
                                                + "\n\nFIX THESE RULE BREAKS and return the complete JSON again:\n- " + "\n- ".join(problems))
        try:
            result, _ = await asyncio.to_thread(gateway_json, SUGGEST, prompt, "engine_advisor", 2500)
        except Exception as exc:
            log.warning("direct suggestion %s: round %d failed: %s", sid, attempt + 1, type(exc).__name__)
            rounds.append({"round": attempt + 1, "error": type(exc).__name__})
            if not answered:
                continue                       # nothing usable yet: ask again
            break                              # keep the last usable answer
        answered = True
        value, problems = _check(result if isinstance(result, dict) else {})
        rounds.append({"round": attempt + 1, "problems": problems, "caption": value.get("caption", "")[:400], "keyword": value.get("keyword", "")})
        if not problems and value.get("caption"):
            break
        if not value.get("caption"):
            problems = [*problems, "the caption is empty"]
    if answered and problems and value.get("caption"):
        # the checklist failed after the corrections: drop only the smart DM, keep the caption (without its keyword call to action)
        value, _ = _check({**value, "smart": False, "caption": re.sub(r"\n[^\n]*کامنت کن[^\n]*", "", str(value.get("caption") or ""))})
        rounds.append({"dropped_smart_dm": True, "remaining_problems": problems})
    caption = str(value.get("caption") or "").strip()
    if not caption:
        _trace({"kind": "suggestion", "id": sid, "user": user, "source": body.source.model_dump(exclude_none=True), "rounds": rounds, "result": None})
        raise HTTPException(502, {"error": "writer_failed", "message": "نوشتن کپشن انجام نشد. دوباره امتحان کنید."})
    smart = bool(value.get("keyword"))
    out = {"suggestion_id": sid, "title": str(value.get("title") or title or "")[:120], "caption": caption[:2200], "smart": smart,
           "keyword": value.get("keyword") or "", "promise": value.get("promise") or "", "message": value.get("message") or "",
           "message2": value.get("message2") or "", "button": value.get("button"), "public_replies": value.get("public_replies") or [],
           "follow_gate": bool(value.get("follow_gate")) if smart else False}
    _trace({"kind": "suggestion", "id": sid, "user": user, "source": body.source.model_dump(exclude_none=True), "rounds": rounds, "result": out})
    log.info("direct suggestion %s: %d round(s), smart DM %s", sid, len([r for r in rounds if "round" in r]), "on" if smart else "off")
    return out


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
    inbox_id: str | None = None
    goal: str | None = None                       # content | lead | api | consult | agent, only when the person chose one
    link: str = Field("", max_length=1000)        # only a link the person gave
    notes: str = Field("", max_length=1500)       # what the person wants, in their own words
    # older clients still send these; DirectGPT writes the post itself from `video`, so they are not forwarded
    suggestion_id: str = ""
    caption: str = Field("", max_length=2200)
    suggestion: SmartDM | None = None


class Post(BaseModel):
    source: Source
    suggestion_id: str = ""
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
    keep = ("id", "kind", "status", "progress", "note", "error", "post_id", "permalink", "direct_url", "open_url", "telegram_url", "smart_dm", "created_at", "updated_at")
    return {k: value.get(k) for k in keep if k in value}


GOALS = ("content", "lead", "api", "consult", "agent")


def _material(video: Path) -> dict:
    """What the video is and says, from the files next to the output: the Claude motion film's direction (summary + narration lines) or the
    talking reel's transcript. DirectGPT writes the caption, keyword, DM and replies from this, so the transcript is the most important part."""
    for folder in list(video.parents)[:5]:
        try:
            film = folder / "claude_motion.json"
            if film.is_file():
                direction = json.loads(film.read_text(encoding="utf-8")).get("direction") or {}
                lines = [str(b.get("line") or "").strip() for b in (direction.get("beats") or []) if isinstance(b, dict)]
                lines = [l for l in lines if l]
                summary = "\n".join(x for x in [str(direction.get("summary") or "").strip(), *lines] if x)
                return {"kind": "motion", "title": str(direction.get("title") or "").strip("«» "), "summary": summary, "transcript": " ".join(lines)}
            transcript = folder / "transcript.json"
            if transcript.is_file():
                value = json.loads(transcript.read_text(encoding="utf-8"))
                text = " ".join(str(x.get("text") or "").strip() for x in (value.get("sentences") or value.get("segments") or []) if isinstance(x, dict)) \
                    or str(value.get("text") or "")
                if text.strip():
                    return {"kind": "talking", "transcript": text.strip()}
        except Exception:
            continue
    return {"kind": "other"}


def _duration(video: Path) -> int | None:
    import subprocess
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(video)],
                             capture_output=True, text=True, timeout=20).stdout.strip()
        return max(1, round(float(out)))
    except Exception:
        return None


async def _video(user: str, cid: str, title: str, path: Path, body: Handoff) -> dict:
    material = await asyncio.to_thread(_material, path)
    asks: list[str] = []
    chat_title = ""
    if cid:
        try:
            from app.studio_store import repo
            conversation = await repo.get_conversation(cid, user)
            chat_title = str(conversation.get("title") or "").strip()
            asks = [str(m["content"]).strip() for m in (conversation.get("messages") or []) if m.get("role") == "user" and m.get("content")][-4:]
        except Exception:
            pass
    video: dict = {"title": (body.title or title or material.get("title") or chat_title)[:200],
                   "summary": str(material.get("summary") or "")[:4000], "transcript": str(material.get("transcript") or "")[:20000],
                   "kind": material["kind"], "language": "fa"}
    if not (video["title"] or video["summary"] or video["transcript"]):
        video["title"] = "ویدیوی ساخته‌شده با ادیتور جی‌پی‌تی"
    duration = await asyncio.to_thread(_duration, path)
    if duration: video["duration_s"] = duration
    # DirectGPT chooses the goal and the link itself from the video: sending video.goal / video.link is rejected (400)
    notes = body.notes.strip() or "\n".join(a[:600] for a in asks)
    if notes: video["notes"] = notes[:1500]
    return {k: v for k, v in video.items() if v not in ("", None)}


@router.post("/handoff")
async def handoff(request: Request, body: Handoff):
    """Hand the video to DirectGPT with what it is about; DirectGPT writes the caption, keyword, DM, public replies, follow gate and flow itself
    (one writer, one set of rules: its doc «تغییر مسئولیت»). The editor no longer sends a caption or a suggestion."""
    return await _make_handoff(_user(request), body)


async def _make_handoff(user: str, body: Handoff, fresh: str = "") -> dict:
    """The handoff itself (the panel's button and the Telegram button share it). `fresh` changes the idempotency key (a new handoff per day for the Telegram link, which lives 24 h)."""
    path, title, cid = await _resolve(user, body.source)
    story = body.content_type == "story"
    video = await _video(user, cid, title, path, body)
    payload: dict = {"video_url": await _signed_url(path, user), "content_type": "story" if story else "reel",
                     "title": video.get("title", "")[:120], "video": video}
    if body.inbox_id: payload["inbox_id"] = str(body.inbox_id)
    key = _key("handoff", path, "video-v2", body.inbox_id or "", body.notes.strip(), payload["content_type"], fresh)
    value = await _call(user, "POST", "/link/v1/handoffs", json_body=payload, headers={"Idempotency-Key": key},
                        fallback="فرستادن ویدیو به دایرکت جی‌پی‌تی انجام نشد.")
    log.info("direct handoff: user %s -> %s (%s, transcript %d chars)", user, value.get("id"), video.get("kind"), len(video.get("transcript", "")))
    _trace({"kind": "handoff", "id": value.get("id"), "user": user, "title": video.get("title"), "video_kind": video.get("kind"),
            "duration_s": video.get("duration_s"), "summary": video.get("summary", "")[:400],
            "transcript_chars": len(video.get("transcript", "")), })
    return _job_view(value)


def _source_of(token: str, cid: str) -> Source | None:
    """The Source the Studio's ?publish= token names (p:<project> | m:<motion>:<version> | a:<attachment>)."""
    kind, _, rest = token.partition(":")
    if kind == "p" and rest:
        return Source(project_id=rest, conversation_id=cid)
    if kind == "m" and rest:
        motion, _, version = rest.partition(":")
        return Source(motion_id=motion, version=int(version) if version.isdigit() else None, conversation_id=cid)
    if kind == "a" and rest:
        return Source(attachment_id=rest, conversation_id=cid)
    return None


def telegram_open_url(user: str, cid: str, token: str) -> str:
    """The button under a video in Telegram that opens DirectGPT's own bot with this video: a signed link (14 days) that makes a FRESH handoff when pressed
    (a handoff itself lives 24 h and opens once) and then redirects to the bot's deep link. "" when the link or the output is unknown."""
    if not configured() or not _source_of(token, cid):
        return ""
    code = _fernet().encrypt(json.dumps([user, cid, token]).encode()).decode()
    return f"{_public_base()}/integrations/direct/tg/{code}"


async def telegram_bot_url(user: str, cid: str, token: str) -> str:
    """The DirectGPT bot's own deep link (https://t.me/directgptai?start=h_<id>) for this video: the handoff is made NOW (the video and its text go to
    DirectGPT), so the button opens the bot inside Telegram. The handoff lives 24 h and opens once; if it cannot be made now, the signed fallback link
    (fresh handoff when pressed) is returned instead. "" when DirectGPT is not configured or the output is unknown."""
    import uuid
    if not configured():
        return ""
    source = _source_of(token, cid)
    if not source:
        return ""
    try:
        value = await _make_handoff(user, Handoff(source=source), fresh=uuid.uuid4().hex)
        link = str(value.get("telegram_url") or "")
        if link.startswith("https://t.me/"):
            return link
    except Exception:
        log.warning("DirectGPT handoff for the Telegram button failed", exc_info=True)
    return telegram_open_url(user, cid, token)


def _page(message: str, status: int = 400):
    from fastapi.responses import HTMLResponse
    return HTMLResponse(f'<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><body dir="rtl" '
                        f'style="font-family:sans-serif;background:#0b0b0b;color:#eee;display:grid;place-items:center;min-height:100vh;margin:0"><p style="max-width:28em;padding:24px;line-height:2">{message}</p>', status_code=status)


@router.get("/tg/{code}")
async def telegram_open(code: str):
    """Pressed from Telegram (no sign-in here: the signed link names the person): make a fresh handoff and go to DirectGPT's Telegram bot with it."""
    import time
    from cryptography.fernet import InvalidToken
    from fastapi.responses import RedirectResponse
    try:
        user, cid, token = json.loads(_fernet().decrypt(code.encode(), ttl=14 * 86400))
    except (InvalidToken, ValueError):
        return _page("این لینک معتبر نیست یا منقضی شده است. از ادیتور دوباره دکمهٔ انتشار را بزنید.")
    source = _source_of(token, cid)
    if not source:
        return _page("این لینک معتبر نیست.")
    try:
        value = await _make_handoff(user, Handoff(source=source), fresh=str(int(time.time() // 43200)))
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, dict) else {}
        return _page(str(detail.get("message") or "فرستادن ویدیو به دایرکت جی‌پی‌تی انجام نشد؛ کمی بعد دوباره امتحان کنید."), 502)
    target = str(value.get("telegram_url") or "")
    if not target.startswith("https://t.me/"):
        return _page("دایرکت جی‌پی‌تی هنوز لینک ربات را نداد؛ از دکمهٔ انتشار در ادیتور استفاده کنید.", 502)
    return RedirectResponse(target, status_code=302, headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})


@router.post("/posts")
async def publish(request: Request, body: Post):
    user = _user(request)
    path, title, _ = await _resolve(user, body.source)
    story = body.content_type == "story"
    payload: dict = {"video_url": await _signed_url(path, user), "content_type": "story" if story else "reel", "title": (body.title or title or _film_title(path) or "")[:120]}
    if body.inbox_id: payload["inbox_id"] = str(body.inbox_id)
    if body.caption.strip() and not story: payload["caption"] = body.caption.strip()[:2200]
    if body.publish_at: payload["publish_at"] = body.publish_at
    smart = None if story else _dm(body.smart_dm, full=True)
    if smart: payload["smart_dm"] = smart
    key = _key("post", path, body.inbox_id or "", body.publish_at or "", body.caption, json.dumps(smart or {}, sort_keys=True, ensure_ascii=False))
    value = await _call(user, "POST", "/link/v1/posts", json_body=payload, headers={"Idempotency-Key": key}, fallback="انتشار در دایرکت جی‌پی‌تی شروع نشد.")
    log.info("direct post: user %s -> %s (suggestion %s)", user, value.get("id"), body.suggestion_id or "-")
    _trace({"kind": "post", "id": value.get("id"), "user": user, "suggestion_id": body.suggestion_id, "title": payload.get("title"),
            "caption": payload.get("caption", ""), "smart_dm": payload.get("smart_dm"), "publish_at": payload.get("publish_at")})
    return _job_view(value)


@router.get("/jobs/{kind}/{job_id}")
async def job(request: Request, kind: str, job_id: str):
    user = _user(request)
    if kind not in ("posts", "handoffs") or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", job_id):
        raise HTTPException(404)
    return _job_view(await _call(user, "GET", f"/link/v1/{kind}/{job_id}"))
