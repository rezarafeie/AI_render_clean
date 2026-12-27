"""Authenticated API for the chat-first Video Studio."""
from __future__ import annotations

import asyncio
import logging
import time
import copy
import json
import re
import shutil
from typing import Literal, Optional
from pathlib import Path

from fastapi import APIRouter, File, Header, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, StreamingResponse, JSONResponse
from pydantic import BaseModel, Field

from app.config import settings
from app import jobs as jobstore
from app.studio_orchestrator import cancel_project, confirm_action, dispatch_message, resume_project, sync_conversation
from app.studio_store import ROOT, repo
from app.studio_tools import list_tools
from app.job_access import admin_view_as, get_job_for_request, is_local_auth_bypass

log = logging.getLogger(__name__)

router = APIRouter(prefix="/studio", tags=["studio"])


@router.post('/media-session')
async def media_session(request: Request):
    from app.media_session import COOKIE
    from app.auth_routes import _cookie_secure
    response = JSONResponse({'ok': True}, headers={'Cache-Control': 'no-store'})
    bearer = request.headers.get('authorization', '')
    if bearer.startswith('Bearer '):
        response.set_cookie(COOKIE, bearer[7:], max_age=900, httponly=True,
                            secure=_cookie_secure(request), samesite='lax', path='/')
    return response

from app.studio_ingest import AUDIO_EXTENSIONS, IMAGE_EXTENSIONS, MAX_BYTES, IngestError, VIDEO_EXTENSIONS, attachment_folder, finalize, kind_of


def _user(request: Request) -> str:
    viewing = admin_view_as(request)                     # an administrator reading a user's chat from the admin lists: reads only (see app.job_access.admin_view_as)
    if viewing is not None:
        log.info("administrator %s is viewing user %s: %s", request.state.user.id, viewing, request.url.path)
        return viewing
    return str(request.state.user.id)


def _kind(filename: str) -> str:
    kind = kind_of(filename)
    if kind: return kind
    raise HTTPException(422, "Only supported video, image and audio files can be attached")


_LIVE_FRAME = re.compile(r"s_\d+(?:\.\d+)?\.jpg")


def _stills_dir(job) -> Path | None:
    """Where the talking engine of this job writes its quality-check frames: Talking 5 in claude/, the premium engines in premium/ or premium_motion/."""
    if not job:
        return None
    from app import talking_reel
    try:
        variant = talking_reel.load(job.dir).get("variant")
    except Exception:
        variant = None
    return talking_reel.stills_dir(job.dir, variant)


_VERSION_FILES = {"talking": ("talking_reel_v*.mp4", re.compile(r"talking_reel_v(\d+)\.mp4")),
                  "motion": ("v*.mp4", re.compile(r"v(\d+)\.mp4")),
                  "localize": ("localized_v*.mp4", re.compile(r"localized_v(\d+)\.mp4"))}


def _exports_of(project: dict) -> tuple[Path | None, str]:
    """The folder that holds every finished version of the project's video, and the owner its archived (R2) files are recorded under."""
    ref = str(project.get("external_ref") or "")
    if not ref or Path(ref).name != ref:
        return None, ""
    if project.get("engine") == "localize":
        from app import localize
        return localize.LOCALIZE_ROOT / ref / "exports", str(project.get("user_key") or "")
    job = jobstore.get(ref)
    return (job.dir / "exports", str(job.user_id or "")) if job else (None, "")


def _output_files(project: dict) -> list[str]:
    """Every finished version of the project's video (all engines), oldest first: the chat keeps each run as its own message with its own file."""
    kind = _VERSION_FILES.get(str(project.get("engine") or ""))
    if not kind:
        return []
    try:
        exports, owner = _exports_of(project)
        if not exports or not exports.is_dir():
            return []
        from app.media_archive import media_paths
        found = [(int(m[1]), p.name) for p in media_paths(exports, kind[0], owner) if (m := kind[1].fullmatch(p.name))]
        return [name for _, name in sorted(found)]
    except Exception:
        return []


def _version_frames(ref: str | None) -> dict[str, list[str]]:
    """The frames each finished version kept (exports/frames_v<N>/), in time order: the chat shows them under that version's own card."""
    if not ref:
        return {}
    try:
        job = jobstore.get(ref)
        exports = job.dir / "exports" if job else None
        if not exports or not exports.is_dir():
            return {}
        found = {}
        for folder in exports.iterdir():
            match = re.fullmatch(r"frames_v(\d+)", folder.name)
            if match and folder.is_dir():
                names = sorted((p.name for p in folder.iterdir() if _LIVE_FRAME.fullmatch(p.name)), key=lambda n: float(n[2:-4]))
                if names:
                    found[match[1]] = names[:60]
        return found
    except Exception:
        return {}


def _live_frames(ref: str | None) -> list[str]:
    """The reel's own frames the engine renders for its quality check (talking reels: <engine>/stills/s_<seconds>.jpg), in time order."""
    if not ref:
        return []
    try:
        job = jobstore.get(ref)
        folder = _stills_dir(job)
        if not folder or not folder.is_dir():
            return []
        names = [p.name for p in folder.iterdir() if _LIVE_FRAME.fullmatch(p.name)]
        names = sorted(names, key=lambda n: float(n[2:-4]))
        if len(names) > 60:            # spread over the whole reel (the first 60 would hide its end), always keeping the newest
            step = (len(names) - 1) / 59
            names = [names[round(i * step)] for i in range(60)]
        return names
    except Exception:
        return []


def _cloud_attempts(ref: str | None) -> dict | None:
    """Where this project's render runs: the latest cloud render attempts (RunPod) for it from the ledger, with the reason of a failed one."""
    if not ref:
        return None
    try:
        import sqlite3
        from app.render_cloud.settings import CloudSettings
        path = CloudSettings().ledger
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=2)
        db.row_factory = sqlite3.Row
        rows = db.execute("select state, backend, progress, created, updated, details from cloud_render_executions where details like ? "
                          "order by created desc limit 6", (f'%"project_id": "{ref}"%',)).fetchall()
        db.close()
    except Exception:
        return None
    if not rows:
        return None
    def one(r):
        details = json.loads(r["details"] or "{}")
        spec = details.get("render_spec") or {}
        return {"state": r["state"], "backend": r["backend"], "engine": spec.get("engine"), "progress": r["progress"], "created": r["created"],
                "updated": r["updated"], "error": details.get("error_code") or details.get("error") or None}
    attempts = [one(r) for r in rows]
    return {"latest": attempts[0], "attempts": attempts[:4]}


def _public_project(project: dict) -> dict:
    """Remove server-only file paths while preserving asset indices for the UI."""
    result = copy.deepcopy(project)
    state = result.get("state") or {}
    if result.get("status") in ("running", "planning", "queued") or (state.get("last_observed") or {}).get("status") == "running":
        frames = _live_frames(result.get("external_ref"))
        if frames:
            state["live_frames"] = frames
        cloud = _cloud_attempts(result.get("external_ref"))
        if cloud:
            state["cloud_render"] = cloud
    if result.get("engine") == "talking":
        kept = _version_frames(result.get("external_ref"))
        if kept:
            state["version_frames"] = kept
    files = _output_files(result)
    if files:
        state["output_files"] = files
    assets = state.get("source_assets") or []
    state["source_assets"] = [{"index": index, "name": Path(str(item)).name} for index, item in enumerate(assets)]
    inspection = state.get("url_inspection")
    if isinstance(inspection, dict):
        for image in (inspection.get("images") or []) + (inspection.get("screenshots") or []):
            if isinstance(image, dict):
                image.pop("file", None)
    result["state"] = state
    return result


def _public_conversation(conversation: dict) -> dict:
    result = copy.deepcopy(conversation)
    result["projects"] = [_public_project(item) for item in result.get("projects") or []]
    from app.studio_manual import question
    session = result.get('state', {}).get('manual_session')
    result['state']['manual_question'] = question(session) if session and session.get('question_id') else None
    if result['state'].get('scheduled_setup'):                  # a chat that sets up a scheduled task: its assistant's question is the option card
        try:
            from app.scheduled_tasks import setup_question
            result['state']['manual_question'] = setup_question(result['state'])
        except Exception:
            log.exception("scheduled setup question")
    return result


def _public_event(event: dict) -> dict:
    """Scrub legacy and current event payloads before they cross the API boundary."""
    result = copy.deepcopy(event)

    def scrub(value):
        if isinstance(value, dict):
            return {key: scrub(item) for key, item in value.items()
                    if key not in {"file", "path", "source_path"}}
        if isinstance(value, list):
            return [scrub(item) for item in value]
        return value

    data = result.get("data") or {}
    if isinstance(data.get("assets"), list):                  # the prepared files: `file` is a hidden key, the page reads `src` (older events stored `file`)
        data["assets"] = [{**{k: v for k, v in row.items() if k != "file"}, "src": row.get("src") or row.get("file")} for row in data["assets"] if isinstance(row, dict)]
    result["data"] = scrub(data)
    return result


class ConversationCreate(BaseModel):
    title: str = Field(default="گفتگوی جدید", max_length=255)


class ConversationUpdate(BaseModel):
    title: str | None = Field(default=None, max_length=255)
    status_voice_enabled: bool | None = None
    execution_mode: Literal["auto", "manual"] | None = None
    agent_mode: Literal["lite", "medium", "pro", "claude"] | None = None


class MessageCreate(BaseModel):
    content: str = Field(min_length=1, max_length=12_000)
    attachment_ids: list[str] = Field(default_factory=list, max_length=20)
    execution_mode: Literal["auto", "manual"] | None = None
    manual_question_id: str | None = Field(default=None, max_length=64)
    render_target: Literal["server", "browser"] | None = None
    agent_mode: Literal["lite", "medium", "pro", "claude"] | None = None  # omitted: the chat's own engine; "claude" = Claude itself, bare (runs on Pro's container)


class StoryboardUpdate(BaseModel):
    scenes: list[dict] = Field(min_length=1, max_length=20)
    narrator: str | None = Field(default=None, max_length=64)
    voice_style: str | None = Field(default=None, max_length=32)


class LegacyProjectOpen(BaseModel):
    engine: str = Field(pattern="^(motion|talking|localize)$")
    external_ref: str = Field(min_length=4, max_length=64, pattern="^[A-Za-z0-9_-]+$")
    title: str = Field(default="Video project", max_length=255)


@router.post("/conversations", status_code=201)
async def create_conversation(request: Request, body: ConversationCreate):
    from app.agents.store import preference
    value = await repo.create_conversation(_user(request), body.title.strip() or "گفتگوی جدید")
    return await repo.set_conversation(value["id"], _user(request), state={"agent_mode": await preference(_user(request))})


class AgentPreference(BaseModel):
    default_agent_mode: Literal["lite", "medium", "pro"]


@router.get("/agent-preferences")
async def get_agent_preference(request: Request):
    from app.agents.store import preference
    mode = await preference(_user(request))
    return {"default_agent_mode": "lite" if mode == "medium" else mode}       # Medium is hidden


@router.put("/agent-preferences")
async def put_agent_preference(request: Request, body: AgentPreference):
    from app.agents.store import preference
    from app import credits
    await credits.require_paid(_user(request), body.default_agent_mode)
    return {"default_agent_mode": await preference(_user(request), "lite" if body.default_agent_mode == "medium" else body.default_agent_mode)}


class AgentResume(BaseModel):
    decision: Literal["approve", "retry", "cancel"]


@router.post("/agent-runs/{run_id}/resume")
async def resume_agent(request: Request, run_id: str, body: AgentResume):
    from app.agents import store
    from app.agents.dispatcher import dispatch, ensure_available
    user = _user(request)
    if body.decision != "cancel":
        from app import credits
        await credits.gate(user)
    try:
        record = await store.get_run(run_id, user)
        if record["agent_mode"] != "medium" and not record["data"].get("agent"): raise HTTPException(409, "This run is not an agent run")
        if body.decision == "cancel":
            claimed = await store.update(run_id, user, status="cancelled", claim={"waiting_approval", "waiting_job", "failed"})
        else:
            ensure_available("medium")
            if body.decision == "approve":
                claimed = await store.update(run_id, user, status="queued", claim={"waiting_approval"}, patch={"resume": {"approve": True}})
            else:
                # Retry resumes the persisted graph; the operation ledger forbids uncertain writes.
                from app.studio_flags import generation
                claimed = await store.update(run_id, user, status="queued", claim={"failed"},
                    patch={"stop_generation": generation(user, record["conversation_id"])})
            if claimed: await dispatch(run_id, user)
        if not claimed: raise HTTPException(409, "This run has already advanced; refresh the conversation")
        await repo.emit(record["conversation_id"], "agent.run.updated", {"run_id": run_id,
                        "agent_mode": record["agent_mode"], "status": claimed["status"]})
        return {"id": run_id, "status": claimed["status"]}
    except KeyError: raise HTTPException(404, "execution not found")
    except ValueError as exc: raise HTTPException(409, str(exc))


@router.get("/home")
async def studio_home(request: Request):
    """The start page: latest edits with their real state, suggestions made from the person's own work and the InstaGPT connection."""
    from app import studio_home
    return await studio_home.build(_user(request))


@router.get("/projects-overview")
async def projects_overview(request: Request):
    """The Projects page: a card per chat that made something (kind, state, thumbnail)."""
    from app import studio_overview
    return await studio_overview.build(_user(request))


@router.get("/projects/{project_id}/thumb")
async def project_thumb(request: Request, project_id: str):
    """A still of a finished talking / localized video (cut once, then kept)."""
    from app import studio_overview
    try: project = await repo.get_project(project_id, _user(request))
    except KeyError: raise HTTPException(404, "project not found")
    ref, video = project.get("external_ref"), None
    if project["engine"] == "localize" and ref:
        from app import localize
        state = localize.load(ref)
        video = localize.LOCALIZE_ROOT / ref / state.get("output", "") if state.get("output") else None
    elif project["engine"] == "talking" and ref:
        from app import talking_reel
        job = jobstore.get(ref); state = talking_reel.load(job.dir) if job else {}
        relative = state.get("output")
        video = (job.dir / relative).resolve() if job and relative else None
        if video and not video.is_relative_to((job.dir / "exports").resolve()): video = None
    if not video or not video.is_file(): raise HTTPException(404, "output is not ready")
    path = await asyncio.to_thread(studio_overview.cut_frame, video, project_id)
    if not path: raise HTTPException(404, "no frame")
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})


@router.get("/home/suggestions")
async def studio_home_suggestions(request: Request):
    """The model's suggestions for the start page; slow (a model answers), so the page asks for them after it has already shown itself."""
    from app import studio_home
    return await studio_home.model_suggestions(_user(request))


class TranscriptionPrefs(BaseModel):
    engine: Literal["auto", "elevenlabs", "whisper"]
    whisper_model: Literal["", "base", "small", "medium", "large-v3"] = ""


@router.get("/transcription-preferences")
async def get_transcription_preferences(request: Request):
    """Which speech-to-text the person's videos use, with what each choice costs."""
    from app import transcribe_prefs
    return {**transcribe_prefs.get(_user(request)), "elevenlabs_usd_per_hour": transcribe_prefs.ELEVENLABS_USD_PER_HOUR,
            "long_video_minutes": 15, "models": list(transcribe_prefs.WHISPER_MODELS)}


@router.put("/transcription-preferences")
async def put_transcription_preferences(request: Request, body: TranscriptionPrefs):
    from app import transcribe_prefs
    value = transcribe_prefs.put(_user(request), body.engine, body.whisper_model)
    return {**value, "elevenlabs_usd_per_hour": transcribe_prefs.ELEVENLABS_USD_PER_HOUR, "long_video_minutes": 15, "models": list(transcribe_prefs.WHISPER_MODELS)}


@router.get("/instagpt")
async def studio_instagpt(request: Request):
    """The InstaGPT page's connection and public numbers for the header button (connected is null while unknown)."""
    from app import studio_home
    return studio_home.instagram_summary(await studio_home.hermes_state(_user(request)))


@router.get("/conversations")
async def list_conversations(request: Request):
    return await repo.list_conversations(_user(request))


@router.post("/legacy/open")
async def open_legacy_project(request: Request, body: LegacyProjectOpen):
    """Attach an existing owned job to Studio without duplicating the engine job."""
    user_key = _user(request)
    for summary in await repo.list_conversations(user_key):
        conversation = await repo.get_conversation(summary["id"], user_key)
        if any(project.get("external_ref") == body.external_ref for project in conversation.get("projects", [])):
            return _public_conversation(conversation)

    if body.engine == "localize":
        from app import localize
        try:
            legacy = localize.load(body.external_ref)
        except KeyError as exc:
            raise HTTPException(404, "project not found") from exc
        if not is_local_auth_bypass(request) and str(legacy.get("user_id")) != user_key:
            raise HTTPException(403, "You do not have access to this project")
        title = str(legacy.get("title") or legacy.get("name") or body.title)
    else:
        job = get_job_for_request(request, body.external_ref)
        title = str(job.raw_name or (job.plan_data or {}).get("title") or body.title)

    conversation = await repo.create_conversation(user_key, title)
    project = await repo.create_project(conversation["id"], user_key, body.engine, title,
        {"last_observed": {}, "imported_legacy": True}, body.external_ref)
    await repo.add_message(conversation["id"], user_key, "assistant",
        "این پروژه به Studio اضافه شد. می‌توانید ادامهٔ تدوین و تغییرات بعدی را همین‌جا درخواست کنید.")
    await sync_conversation(conversation["id"], user_key)
    return _public_conversation(await repo.get_conversation(conversation["id"], user_key))


@router.get('/conversations/{conversation_id}/event-history')
async def event_history(request: Request, conversation_id: str, after: int = Query(0, ge=0), before: Optional[int] = Query(None, ge=0)):
    try:
        events = await repo.events(conversation_id, _user(request), after, limit=500, before=before)
        return [_public_event(event) for event in events]
    except KeyError:
        raise HTTPException(404, 'conversation not found')


_SYNCED: dict[tuple[str, str], float] = {}
_SYNCING: set[tuple[str, str]] = set()


def _sync_in_background(conversation_id: str, user_key: str, every: float = 6.0) -> None:
    """The jobs' state is synced off the request path, at most every few seconds per chat: opening a chat no longer waits ~2 s for it on every load
    (the page polls; the next answer, and the live event stream, carry what the sync found). 2026-11-17."""
    key = (conversation_id, user_key)
    if key in _SYNCING or time.monotonic() - _SYNCED.get(key, 0.0) < every:
        return
    _SYNCING.add(key)

    async def go():
        try:
            await sync_conversation(conversation_id, user_key)
        except KeyError:
            pass
        except Exception:
            log.warning("background conversation sync failed", exc_info=True)
        finally:
            _SYNCED[key] = time.monotonic()
            _SYNCING.discard(key)
    asyncio.get_running_loop().create_task(go())


@router.get("/conversations/{conversation_id}")
async def get_conversation(request: Request, conversation_id: str, messages: Optional[int] = Query(None, ge=1, le=200)):
    """`messages=N` returns only the newest N messages (`messages_has_more`, `events_from` say what lies before); without it, all of them as before."""
    try:
        _sync_in_background(conversation_id, _user(request))
        conversation = await repo.get_conversation(conversation_id, _user(request), message_limit=messages)
        from app.studio_orchestrator import conversation_busy
        payload = _public_conversation(conversation)
        from app.agents.store import runs
        records = await runs(conversation_id, _user(request), checked=True)
        busy_task = asyncio.create_task(asyncio.to_thread(conversation_busy, conversation, _user(request), records))
        ledger = {}
        try:
            from app.routers.agent_proxy import run_ledger_cached
            ledger = await run_ledger_cached([r for r in records if r["agent_mode"] == "pro"])
        except Exception:
            pass

        def pro_usage(r):
            # The whole run: the agent's own calls and the engines' calls it started (the ledger), not only the agent's messages.
            state = {k: (r["data"].get("pro") or {}).get(k) for k in ("spent_credits", "budget_credits", "turns", "calls")}
            state["elevenlabs_credits"] = (r["data"].get("managed") or {}).get("eleven_credits")
            used = ledger.get(r["id"]) or {}
            if used.get("credits", 0) > int(state.get("spent_credits") or 0):
                state["agent_credits"] = state.get("spent_credits")
                state["spent_credits"] = used["credits"]
                state["engine_credits"] = used["credits"] - used.get("agent", 0)
            return state
        payload["agent_runs"] = [{"id": r["id"], "message_id": r["message_id"], "agent_mode": r["agent_mode"],
                                  "status": r["status"], "plan": r["data"].get("plan"), "error": r["data"].get("error"),
                                  **({"pro": pro_usage(r)} if r["agent_mode"] == "pro" else {})}
                                 for r in records]
        try:
            payload["credits_used"] = await _chat_credits(conversation_id, _user(request), conversation.get("projects") or [])
        except Exception:
            log.warning("chat credits could not be read", exc_info=True)
        from app import credit_stop
        payload["credit_stop"] = credit_stop.waiting(_user(request), conversation_id)
        payload["busy"] = await busy_task      # the server's own word, whichever process is working
        return payload
    except KeyError:
        raise HTTPException(404, "conversation not found")


async def _chat_credits(conversation_id: str, user_key: str, projects: list) -> int:
    """Everything this chat used, from the credit ledger: its own calls (the agent, Lite, Medium) and every engine it started (motion, vox, narration,
    QC... each under its own job id), plus calls of its films that carry the film but not the chat (a render started from a button)."""
    from sqlalchemy import select, func, or_, and_
    from app.credits import _session, CreditLedger
    refs = {str(p.get(k)) for p in projects for k in ("id", "external_ref") if p.get(k)}
    where = CreditLedger.conversation_id == conversation_id
    if refs:
        where = or_(where, and_(CreditLedger.conversation_id.is_(None), CreditLedger.project_id.in_(refs)))
    async with _session() as db:
        total = (await db.execute(select(func.sum(-CreditLedger.amount)).where(CreditLedger.user_id == str(user_key), CreditLedger.kind == "usage", where))).scalar()
    return int(total or 0)


class AdviceTurn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=4000)


class EngineAdvice(BaseModel):
    messages: list[AdviceTurn] = Field(min_length=1, max_length=16)


ENGINE_ADVISOR = """You are EditorGPT's engine advisor, chatting in Persian with a person who wants a video. Read what they want (and the earlier turns),
think it through, and either ask ONE short clarifying question (only when the answer would change the engine or the prompt: what they have - their own
footage, a product link, only an idea -, length, platform, the look) or give the final recommendation. Never ask more than two questions in the whole chat;
if enough is known, recommend.
Engines:
- lite: fast and cheap; the studio's fixed flows: editing a talking-head reel from their own footage (cuts, captions, graphics, music), an ad reel from a
  product link, a motion graphic / kinetic typography / explainer from text, a Vox-style documentary, a brand intro, finding clips in a long video,
  dubbing/translation. The right choice whenever the request is one of these, even if long or detailed.
- pro: experimental, slow and costly but the most capable: a custom film no fixed flow makes, a look copied closely from a sample, mixing engines,
  an unusual or long project, or after Lite did not manage it.
- claude: experimental; plain Claude with none of the studio's tools, skills or Persian craft (it installs what it needs and renders by itself). Recommend
  it ONLY when the person explicitly wants to compare with plain Claude.
Prefer the cheapest engine that does the job well.
Return JSON {"steps": ["<2-4 very short Persian lines: what you noticed while reading, e.g. «نوع کار: ریلز تبلیغاتی از لینک محصول»>"],
"reply": "<what you say to the person, Persian, 1-3 sentences, warm and plain>",
"question": null or {"text": "<the one question>", "options": ["<2-4 short tappable answers>"]},
"recommendation": null or {"engine": "lite"|"pro"|"claude", "title": "<3-6 word name of the job>", "why": "<one or two sentences>",
"prompt": "<the full prompt to send, in the person's language: what to make, length and format if known, style, voice, music; keep every link and fact
they gave; invent no product facts>", "attach": "<files to attach, else empty>", "tips": ["<up to 3 short tips>"]}}
Exactly one of question / recommendation is set."""


@router.post("/engine-advice")
async def engine_advice(request: Request, body: EngineAdvice):
    """The guide page's advisor chat (Sonnet): reads the request, shows what it noticed, asks at most a couple of questions, then recommends an
    engine (lite / medium / pro / claude) with a ready prompt. Each turn is one small model call, billed to the person like every call."""
    _user(request)
    from brain.llm import gateway_json
    transcript = "\n".join(("Person: " if t.role == "user" else "Advisor: ") + t.content.strip() for t in body.messages)
    try:
        result, _ = await asyncio.to_thread(gateway_json, ENGINE_ADVISOR, transcript, "engine_advisor", 1500)
    except Exception:
        log.warning("engine advisor failed", exc_info=True)
        raise HTTPException(502, "مشاور الان در دسترس نیست؛ کمی بعد دوباره امتحان کنید.")
    result = result if isinstance(result, dict) else {}
    question = result.get("question") if isinstance(result.get("question"), dict) else None
    rec = result.get("recommendation") if isinstance(result.get("recommendation"), dict) else None
    if rec:
        engine = str(rec.get("engine") or "lite").lower()
        rec = {"engine": engine if engine in {"lite", "pro", "claude"} else "lite", "title": str(rec.get("title") or "")[:80],
               "why": str(rec.get("why") or "")[:600], "prompt": str(rec.get("prompt") or body.messages[0].content)[:4000],
               "attach": str(rec.get("attach") or "")[:300], "tips": [str(t)[:200] for t in (rec.get("tips") or []) if str(t).strip()][:3]}
        question = None
    elif question:
        question = {"text": str(question.get("text") or "")[:400], "options": [str(o)[:80] for o in (question.get("options") or []) if str(o).strip()][:4]}
    return {"steps": [str(x)[:160] for x in (result.get("steps") or []) if str(x).strip()][:4], "reply": str(result.get("reply") or "")[:800],
            "question": question, "recommendation": rec}


@router.get("/conversations/{conversation_id}/messages")
async def older_messages(request: Request, conversation_id: str, before: int = Query(..., ge=1), limit: int = Query(30, ge=1, le=100)):
    """The messages just before message `before`, for scrolling up in a long chat."""
    try:
        return await repo.older_messages(conversation_id, _user(request), before, limit)
    except KeyError:
        raise HTTPException(404, "conversation not found")


@router.patch("/conversations/{conversation_id}")
async def update_conversation(request: Request, conversation_id: str, body: ConversationUpdate):
    try:
        changes = body.model_dump(exclude_unset=True)
        mode = changes.pop("execution_mode", None)
        agent_mode = changes.pop("agent_mode", None)
        if mode or agent_mode:
            old = await repo.get_conversation(conversation_id, _user(request))
            changes["state"] = {**old.get("state", {})}
            if mode: changes["state"]["execution_mode"] = mode
            if agent_mode: changes["state"]["agent_mode"] = agent_mode
            if mode == 'auto': changes['state']['manual_session'] = None
        return await repo.set_conversation(conversation_id, _user(request), **changes)
    except KeyError:
        raise HTTPException(404, "conversation not found")


@router.post("/conversations/{conversation_id}/attachments", status_code=201)
async def upload_attachment(request: Request, conversation_id: str, file: UploadFile = File(...)):
    user_key = _user(request)
    try:
        await repo.get_conversation(conversation_id, user_key)
    except KeyError:
        raise HTTPException(404, "conversation not found")
    original = Path(file.filename or "attachment").name
    kind = _kind(original); suffix = Path(original).suffix.lower()
    folder = attachment_folder(user_key, conversation_id)
    temporary = folder / f"uploading_{id(file)}{suffix}"
    size = 0
    try:
        with open(temporary, "wb") as target:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_BYTES[kind]: raise HTTPException(413, f"{kind} attachment is too large")
                target.write(chunk)
        if size == 0: raise HTTPException(422, "attachment is empty")
        attachment = await finalize(user_key, conversation_id, temporary, original, kind,
                                    file.content_type or "application/octet-stream", size)
        return {key: attachment[key] for key in ("id", "kind", "filename", "mime_type", "size_bytes")}
    except HTTPException:
        temporary.unlink(missing_ok=True); raise
    except IngestError as exc:
        temporary.unlink(missing_ok=True)
        if exc.__class__.__name__ == "QuotaExceeded": raise HTTPException(413, str(exc)) from exc
        raise HTTPException(422, "The attachment could not be validated") from exc
    except Exception as exc:
        temporary.unlink(missing_ok=True)
        raise HTTPException(422, "The attachment could not be validated") from exc


class LibraryAttach(BaseModel):
    file_id: str = Field(min_length=3, max_length=200)
    defer: bool = False
    name: str = Field(default="", max_length=300)            # shown in the composer while a discovery clip is being cut


@router.post("/conversations/{conversation_id}/attachments/library", status_code=201)
async def attach_from_library(request: Request, conversation_id: str, body: LibraryAttach):
    """Use a file the person already has (an earlier upload, a Drive import or a render) in this chat, without uploading it again."""
    from app import studio_files
    user_key = _user(request)
    if body.file_id.startswith("clip:"):
        # Already finished and attached by the server while the page was away: the same attachment, not a second copy.
        try: done = studio_files.ready_clip(await repo.get_conversation(conversation_id, user_key, message_limit=1), body.file_id)
        except KeyError: raise HTTPException(404, "conversation not found")
        if done:
            await asyncio.to_thread(studio_files.settle_clip, user_key, conversation_id, body.file_id)
            return {key: done[key] for key in ("id", "kind", "filename", "mime_type", "size_bytes")}
    try:
        attachment = await studio_files.attach(user_key, conversation_id, body.file_id, defer=body.defer)
    except KeyError: raise HTTPException(404, "file not found")
    except IngestError as exc: raise HTTPException(413 if exc.__class__.__name__ == "QuotaExceeded" else 422, str(exc))
    if attachment is None:
        # Cut on the server and attached by it when ready, even if the page closes; the chat remembers the waiting clip.
        await asyncio.to_thread(studio_files.pending_clip, user_key, conversation_id, body.file_id, body.name or "کلیپ کشف‌شده")
        return JSONResponse({"status": "preparing"}, status_code=202, headers={"Retry-After": "3"})
    if body.file_id.startswith("clip:"):
        await asyncio.to_thread(studio_files.settle_clip, user_key, conversation_id, body.file_id)
    return {key: attachment[key] for key in ("id", "kind", "filename", "mime_type", "size_bytes")}


@router.post("/conversations/{conversation_id}/attachments/library/settle")
async def settle_library_clip(request: Request, conversation_id: str, body: LibraryAttach):
    """The composer has the clip (or the person removed it): the chat no longer waits for it."""
    from app import studio_files
    try: await repo.get_conversation(conversation_id, _user(request), message_limit=1)
    except KeyError: raise HTTPException(404, "conversation not found")
    await asyncio.to_thread(studio_files.settle_clip, _user(request), conversation_id, body.file_id)
    return {"ok": True}


@router.get("/files")
async def list_files(request: Request):
    """Everything the person has stored: uploads, Drive imports and rendered videos, with the space used and the limit."""
    from app import studio_files
    return await studio_files.library(_user(request))


@router.delete("/files/{file_id}")
async def delete_file(request: Request, file_id: str):
    from app import studio_files
    try: return await studio_files.delete_file(_user(request), file_id)
    except (KeyError, ValueError): raise HTTPException(404, "file not found")
    except studio_files.Busy as exc: raise HTTPException(409, str(exc))


@router.delete("/projects/{project_id}")
async def delete_project(request: Request, project_id: str):
    from app import studio_files
    try: return await studio_files.delete_project(_user(request), project_id)
    except KeyError: raise HTTPException(404, "project not found")
    except studio_files.Busy as exc: raise HTTPException(409, str(exc))


@router.delete("/conversations/{conversation_id}")
async def delete_conversation(request: Request, conversation_id: str):
    from app import studio_files
    try: return await studio_files.delete_conversation(_user(request), conversation_id)
    except KeyError: raise HTTPException(404, "conversation not found")
    except studio_files.Busy as exc: raise HTTPException(409, str(exc))


@router.api_route("/conversations/{conversation_id}/attachments/{attachment_id}", methods=["GET", "HEAD"])  # HEAD: the chat picks image/video/audio from its content type
async def get_attachment(request: Request, conversation_id: str, attachment_id: str):
    try:
        user = _user(request)
        item = (await repo.get_attachments([attachment_id], conversation_id, user, restore_media=False))[0]
    except (KeyError, IndexError):
        raise HTTPException(404, "attachment not found")
    from app.media_archive import serve
    return await asyncio.to_thread(serve, request, Path(item["path"]), user,
                                   media_type=item.get("mime_type"), filename=item["filename"])


@router.post("/conversations/{conversation_id}/messages", status_code=202)
async def send_message(request: Request, conversation_id: str, body: MessageCreate):
    user_key = _user(request)
    from app import credits
    await credits.gate(user_key)                      # a new request needs credit; running work stops when it ends (credit_stop)
    try:
        conversation = await repo.get_conversation(conversation_id, user_key)
        if (conversation.get("state") or {}).get("scheduled_setup"):
            # «ساخت با هوش مصنوعی» on the scheduled tasks page: this chat talks to the setup assistant, not to an engine.
            from app.scheduled_tasks import setup_message
            return await setup_message(conversation, user_key, body.content.strip(), body.attachment_ids)
        saved_mode = (conversation.get("state") or {}).get("agent_mode")
        chosen = body.agent_mode or (saved_mode if saved_mode in {"pro", "claude"} else "lite")
        await credits.require_paid(user_key, chosen)
        if chosen == "medium": chosen = "lite"           # Medium is hidden (2026-12-11): its chats, old clients and scheduled tasks run on Lite
        # «Claude»: Claude itself with nothing of the studio around it (no skills, tools, prompt or rules); it runs in Pro's isolated container,
        # so usage, stop, the live steps and the delivery of what it makes work the same.
        raw = chosen == "claude"
        agent_mode = "pro" if raw else chosen
        from app.agents.dispatcher import ensure_available
        from app.agents import store as agent_store
        try: ensure_available(agent_mode)
        except ValueError as exc: raise HTTPException(503, str(exc))
        if agent_mode == "pro":
            active = await agent_store.runs(conversation_id, user_key)
            running = next((r for r in active if r["agent_mode"] == "pro" and r["status"] in {"queued", "running"}), None)
            if running:
                # A message while Pro works is not refused: it joins the running session (the agent reads it at its next step).
                await repo.get_attachments(body.attachment_ids, conversation_id, user_key, restore_media=False)
                message = await repo.add_message(conversation_id, user_key, "user", body.content.strip(), body.attachment_ids, agent_mode="pro")
                added = {"text": body.content.strip(), "attachment_ids": list(body.attachment_ids or [])}
                await agent_store.update(running["id"], user_key, patch=lambda data: {"pro": {**(data.get("pro") or {}), "inbox": list((data.get("pro") or {}).get("inbox") or []) + [added]}})
                await repo.emit(conversation_id, "tool.progress", {"tool": "pro_inbox", "stage": "pro", "message": "پیام شما به Pro رسید؛ بعد از قدم فعلی اعمالش می‌کند.",
                                                                "agent_mode": "pro", "run_id": running["id"]})
                message["agent_run_id"] = running["id"]
                return message
        if agent_mode == "medium":
            active = await agent_store.runs(conversation_id, user_key)
            if any(r["agent_mode"] == "medium" and r["status"] in {"queued", "running", "waiting_approval", "waiting_job"} for r in active):
                raise HTTPException(409, "Medium در همین گفتگو یک اجرای فعال دارد؛ آن را ادامه دهید یا متوقف کنید. انتخاب موتور پیام جدید محفوظ است.")
        if body.render_target == "browser":
            current_id = conversation.get("state", {}).get("current_project_id")
            if current_id and not any(p.get("id") == current_id and p.get("state", {}).get("render_target_override") for p in conversation.get("projects", [])):
                current = await repo.get_project(current_id, user_key)
                active_job = jobstore.get(current.get("external_ref")) if current["engine"] != "localize" else None
                if (current["state"].get("render_started") and current["status"] == "running") or (active_job and active_job.render.status in {"queued", "running"}):
                    raise HTTPException(409, "A backend render is active. Stop it explicitly before switching to this device.")
                await repo.update_project(current_id, user_key, state={**current["state"], "render_target": "browser"})
        preferences = {"agent_mode": chosen}
        from app import engine_tier
        engine_tier.remember(conversation_id, chosen)    # Lite chats write films «balanced», Pro / Claude on Opus
        if body.execution_mode: preferences["execution_mode"] = body.execution_mode
        if body.render_target: preferences["render_target"] = body.render_target
        if preferences:
            await repo.set_conversation(conversation_id, user_key, state={**conversation.get("state", {}), **preferences})
        await repo.get_attachments(body.attachment_ids, conversation_id, user_key, restore_media=False)
        display = body.content.strip()
        session = conversation.get('state', {}).get('manual_session')
        if session and session.get('question_id') and session['question_id'] == body.manual_question_id:
            from app.studio_manual import question
            spec = question(session)
            selected = next((c for c in spec['choices'] if c['value'] == display), None)
            if selected: display = spec['title'] + ': ' + selected['label']
        message = await repo.add_message(conversation_id, user_key, "user", display, body.attachment_ids, agent_mode=agent_mode)
        from app.studio_flags import generation
        record = await agent_store.create_run(conversation_id, user_key, message["id"], agent_mode,
            {"text": body.content.strip(), "attachment_ids": body.attachment_ids, "manual_question_id": body.manual_question_id,
             "initial_project_id": conversation.get("state", {}).get("current_project_id"), "raw": raw})
        await agent_store.update(record["id"], user_key, patch={"stop_generation": generation(user_key, conversation_id)})
    except KeyError:
        raise HTTPException(404, "conversation or attachment not found")
    except ValueError as exc:
        raise HTTPException(409, str(exc))
    from app.agents.dispatcher import dispatch
    await dispatch(record["id"], user_key, lite_dispatch=dispatch_message)
    message["agent_run_id"] = record["id"]
    return message


@router.get("/conversations/{conversation_id}/events")
async def stream_events(request: Request, conversation_id: str,
                        after: int = Query(0, ge=0), last_event_id: str | None = Header(None, alias="Last-Event-ID")):
    user_key = _user(request)
    try: await repo.get_conversation(conversation_id, user_key)
    except KeyError: raise HTTPException(404, "conversation not found")
    try: cursor = max(after, int(last_event_id or 0))
    except ValueError: cursor = after

    async def _sync_quietly():
        try:
            await sync_conversation(conversation_id, user_key)
        except Exception:
            log.warning("studio stream: conversation sync failed", exc_info=True)

    async def generate():
        nonlocal cursor
        from app import studio_live
        quiet, last_sent, last_sync, last_poll = 0, time.monotonic(), 0.0, 0.0
        live_seen = studio_live.newest(conversation_id)             # running text from before this connection is not replayed: the saved message covers it
        subscription = studio_live.Subscription(conversation_id)
        syncing: asyncio.Task | None = None
        try:
            while not await request.is_disconnected():
                # Running text first, the moment it is written (no database in its way). No `id`, so a reconnect's cursor never depends on it.
                sent_live = False
                for item in studio_live.since(conversation_id, live_seen):
                    live_seen = max(live_seen, item["live"])
                    payload = {"type": item["type"], "seq": 0, "data": {**item["data"], "live": True}}
                    yield f"event: {item['type']}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
                    last_sent = time.monotonic(); quiet = 0; sent_live = True
                now = time.monotonic()
                if now - last_sync >= 2.0 and (syncing is None or syncing.done()):
                    # The conversation sync is the heavy part (up to a couple of seconds on a busy server): it runs beside the stream, never in front of it.
                    syncing = asyncio.create_task(_sync_quietly())
                    last_sync = now
                interval = 0.25 if quiet < 8 else 1.0 if quiet < 40 else 2.0
                if now - last_poll >= interval:
                    last_poll = now
                    events = await repo.events(conversation_id, user_key, cursor, check=False)       # access was verified above
                    if events:
                        quiet = 0
                        for event in events:
                            cursor = event["seq"]
                            public_event = _public_event(event)
                            yield f"id: {cursor}\nevent: {event['type']}\ndata: {json.dumps(public_event, ensure_ascii=False)}\n\n"
                        last_sent = time.monotonic()
                    elif not sent_live:
                        quiet += 1
                        if time.monotonic() - last_sent > 25:
                            yield ": keep-alive\n\n"; last_sent = time.monotonic()
                # Wake at once for running text; otherwise wait for the next database poll.
                await subscription.wait(0.05 if sent_live else max(0.02, min(interval, last_poll + interval - time.monotonic())))
        finally:
            subscription.close()
            if syncing is not None and not syncing.done():
                syncing.cancel()
    return StreamingResponse(generate(), media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/conversations/{conversation_id}/events/{event_seq}/audio")
async def event_audio(request: Request, conversation_id: str, event_seq: int):
    try: await repo.get_conversation(conversation_id, _user(request))
    except KeyError: raise HTTPException(404, "conversation not found")
    folder = Path(settings.JOBS_DIR).expanduser() / "studio" / "status_audio" / conversation_id / str(event_seq)
    path = next((item for item in folder.glob("status.*") if item.is_file()), None) if folder.is_dir() else None
    if path is None: raise HTTPException(404, "status narration is not ready")
    return FileResponse(path, media_type="audio/mpeg")


@router.get("/conversations/{conversation_id}/projects")
async def conversation_projects(request: Request, conversation_id: str):
    try: return [_public_project(item) for item in (await repo.get_conversation(conversation_id, _user(request)))["projects"]]
    except KeyError: raise HTTPException(404, "conversation not found")


@router.get("/projects/{project_id}")
async def get_project(request: Request, project_id: str):
    try:
        project = await repo.get_project(project_id, _user(request))
        await sync_conversation(project["conversation_id"], _user(request))
        return _public_project(await repo.get_project(project_id, _user(request)))
    except KeyError: raise HTTPException(404, "project not found")


@router.patch("/projects/{project_id}/storyboard")
async def update_storyboard(request: Request, project_id: str, body: StoryboardUpdate):
    user_key = _user(request)
    try: project = await repo.get_project(project_id, user_key)
    except KeyError: raise HTTPException(404, "project not found")
    if project["engine"] != "motion" or not project.get("external_ref"):
        raise HTTPException(409, "project has no editable storyboard")
    job = jobstore.get(project["external_ref"])
    if not job: raise HTTPException(404, "render job not found")
    from brain.content_creator import update_storyboard
    try: storyboard = update_storyboard(job, body.scenes, body.narrator, body.voice_style)
    except ValueError as exc: raise HTTPException(422, str(exc))
    state = {**project["state"], "storyboard": storyboard}
    return _public_project(await repo.update_project(project_id, user_key, state=state, source="user_ui"))


class VoicePreview(BaseModel):
    text: str = Field(min_length=2, max_length=220)
    narrator: str = Field(default="", max_length=64)
    voice_style: str = Field(default="", max_length=32)


@router.post("/projects/{project_id}/voice-preview")
async def voice_preview(request: Request, project_id: str, body: VoicePreview):
    """A short sample in the chosen narrator and style. It spends a few ElevenLabs characters; the same sample again is served from the cache."""
    try: project = await repo.get_project(project_id, _user(request))
    except KeyError: raise HTTPException(404, "project not found")
    job = jobstore.get(project["external_ref"]) if project["engine"] == "motion" and project.get("external_ref") else None
    if not job: raise HTTPException(404, "render job not found")
    from brain import localize
    if body.narrator and body.narrator not in localize.narrator_ids(): raise HTTPException(422, "This narrator is not available")
    if body.voice_style not in localize.VOICE_STYLES: raise HTTPException(422, "This voice style is not available")

    def make() -> Path:
        folder = job.dir / "voice_preview"
        folder.mkdir(exist_ok=True)
        full, _ = localize.narration_script([body.text], body.voice_style)
        audio, timing = localize._narration_paths(full, folder, body.narrator)
        if not audio.is_file():
            data, alignment = localize._elevenlabs_with_timestamps(full, body.narrator)
            audio.write_bytes(data)
            timing.write_text(json.dumps(alignment, ensure_ascii=False))
        return audio
    try: path = await asyncio.to_thread(make)
    except Exception as exc:
        raise HTTPException(502, "ساخت پیش‌نمایش صدا انجام نشد؛ کمی بعد دوباره تلاش کنید.") from exc
    return FileResponse(path, media_type="audio/mpeg")


@router.get("/projects/{project_id}/scenes/{index}/audio")
async def scene_audio(request: Request, project_id: str, index: int):
    """The narration already generated for one scene of a storyboard video (nothing is generated or paid for here)."""
    try: project = await repo.get_project(project_id, _user(request))
    except KeyError: raise HTTPException(404, "project not found")
    job = jobstore.get(project["external_ref"]) if project["engine"] == "motion" and project.get("external_ref") else None
    if not job: raise HTTPException(404, "render job not found")
    try: records = json.loads((job.dir / "generated" / "generation_checkpoint.json").read_text()).get("narration", [])
    except (OSError, ValueError): records = []
    root = job.dir.resolve()
    for record in records:
        if isinstance(record, dict) and record.get("scene_index") == index:
            path = Path(str(record.get("file_path", ""))).resolve()
            if path.is_file() and root in path.parents:
                return FileResponse(path, media_type="audio/mpeg")
    raise HTTPException(404, "the narration of this scene is not ready yet")


@router.get("/projects/{project_id}/live-frames/{name}")
async def live_frame(request: Request, project_id: str, name: str, version: int | None = None):
    """One frame of the reel being made (the engine's quality-check stills), shown in the render card while it works; with `version`, one
    of the frames that finished version kept."""
    if not _LIVE_FRAME.fullmatch(name):
        raise HTTPException(404, "frame not found")
    try: project = await repo.get_project(project_id, _user(request))
    except KeyError: raise HTTPException(404, "project not found")
    job = jobstore.get(project.get("external_ref")) if project.get("external_ref") else None
    folder = (job.dir / "exports" / f"frames_v{version}") if job and version and version > 0 else _stills_dir(job) if job else None
    path = (folder / name) if folder else None
    if not path or not path.is_file():
        raise HTTPException(404, "frame not found")
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=300"})


@router.post("/actions/{action_id}/confirm")
async def confirm(request: Request, action_id: str):
    try: return await asyncio.to_thread(confirm_action, action_id, _user(request))
    except KeyError: raise HTTPException(404, "action not found")
    except ValueError as exc: raise HTTPException(409, str(exc))


@router.post("/actions/{action_id}/cancel")
async def cancel_action(request: Request, action_id: str):
    try:
        action = await repo.get_action(action_id, _user(request))
        if action["status"] != "pending": raise HTTPException(409, "action is already running or finished")
        return await repo.update_action(action_id, "canceled")
    except KeyError: raise HTTPException(404, "action not found")


@router.post("/projects/{project_id}/cancel")
async def cancel_running_project(request: Request, project_id: str):
    try: return await asyncio.to_thread(cancel_project, project_id, _user(request))
    except KeyError: raise HTTPException(404, "project not found")
    except ValueError as exc: raise HTTPException(409, str(exc))


class ResumeRequest(BaseModel):
    retry_confirmed: bool = Field(default=False,strict=True)


class RenderTargetRequest(BaseModel):
    target: str = Field(pattern="^(server|browser)$")


@router.get('/render-capabilities')
async def render_capabilities(request: Request):
    _user(request)
    return {"device_render_hold": True, "device_compositions": ["remotion-product-v1"],
            "native_engines": ["talking", "localize", "motion"], "companion_required_for_ai": False}


async def _browser_job(request: Request, project_id: str):
    try:
        project = await repo.get_project(project_id, _user(request))
    except KeyError:
        raise HTTPException(404, "project not found")
    job = jobstore.get(project.get("external_ref"))
    if project["engine"] != "motion" or not job:
        raise HTTPException(409, "This engine currently requires server rendering")
    return project, job


@router.patch('/projects/{project_id}/render-target')
async def set_render_target(request: Request, project_id: str, body: RenderTargetRequest):
    try: project = await repo.get_project(project_id, _user(request))
    except KeyError: raise HTTPException(404, "project not found")
    job = jobstore.get(project.get("external_ref")) if project["engine"] != "localize" else None
    if (project["state"].get("render_started") and project["status"] == "running") or (job and job.render.status in {"queued", "running"}):
        raise HTTPException(409, "A server render is already active; it has not been interrupted")
    state = {**project["state"], "render_target": body.target, "render_target_override": True}
    return _public_project(await repo.update_project(project_id, _user(request), state=state))


@router.get('/projects/{project_id}/browser-render')
async def browser_render_manifest(request: Request, project_id: str):
    _, job = await _browser_job(request, project_id)
    from app.browser_render import bundle
    try:
        manifest, _ = await asyncio.to_thread(bundle, job)
    except ValueError as exc:
        raise HTTPException(409, str(exc))
    return manifest


@router.get('/projects/{project_id}/browser-render/assets/{asset_id}')
async def browser_render_asset(request: Request, project_id: str, asset_id: str, revision: str):
    _, job = await _browser_job(request, project_id)
    from app.browser_render import bundle
    try:
        manifest, files = await asyncio.to_thread(bundle, job)
    except ValueError as exc:
        raise HTTPException(409, str(exc))
    if revision != manifest['revision']:
        raise HTTPException(409, "Project changed; prepare a fresh render")
    if asset_id not in files:
        raise HTTPException(404, "asset not found")
    return FileResponse(files[asset_id])


@router.post('/projects/{project_id}/browser-render/output')
async def browser_render_output(request: Request, project_id: str, revision: str, file: UploadFile = File(...)):
    project, job = await _browser_job(request, project_id)
    if project['state'].get('render_target') != 'browser' or job.render.status in {'running', 'queued'}:
        raise HTTPException(409, 'Browser rendering is not selected, or a server render is active')
    from app.browser_render import bundle
    from engine.probe import probe
    import os
    import uuid
    try:
        manifest, _ = await asyncio.to_thread(bundle, job)
    except ValueError as exc:
        raise HTTPException(409, str(exc))
    if revision != manifest['revision']:
        raise HTTPException(409, 'Project changed; output was not installed')
    exports = job.dir / 'exports'
    exports.mkdir(exist_ok=True)
    output = exports / f'browser_{revision[:20]}.mp4'
    if output.is_file():
        return {'output': output.name, 'reused': True}
    temporary = exports / f'.browser-{uuid.uuid4().hex}.mp4'
    try:
        total = 0
        with temporary.open('wb') as sink:
            while chunk := await file.read(1024**2):
                total += len(chunk)
                if total > 256 * 1024**2:
                    raise HTTPException(413, 'Browser output exceeds 256 MB')
                sink.write(chunk)
        info = await asyncio.to_thread(probe, temporary)
        videos = [s for s in info.get('streams', []) if s.get('codec_type') == 'video']
        audio = any(s.get('codec_type') == 'audio' for s in info.get('streams', []))
        expected_audio = bool(manifest['props'].get('music') or any(s.get('narration') for s in manifest['props']['scenes']))
        duration = float(info.get('format', {}).get('duration', 0))
        if not videos or (videos[0].get('width'), videos[0].get('height')) not in {(1080, 1920), (720, 1280)} or abs(duration - manifest['durationInFrames']/30) > .25 or (expected_audio and not audio):
            raise HTTPException(422, 'Output validation failed: dimensions, duration or audio differ from the plan')
        # Recheck the revision after upload, not only before it.
        latest, _ = await asyncio.to_thread(bundle, job)
        if latest['revision'] != revision:
            raise HTTPException(409, 'Project changed during upload')
        os.replace(temporary, output)
        job.render.status = 'done'
        job.render.progress = 100
        job.render.output = output.name
        job.render.preview = False
        job.render.message = 'Rendered on user device; media structure validated'
        if output.name not in job.versions:
            job.versions.append(output.name)
        jobstore._write_status(job)
        await repo.emit(project['conversation_id'], 'tool.completed', {'project_id': project_id, 'tool': 'browser_render', 'message': 'رندر دستگاه دریافت شد؛ مدت، ابعاد و وجود صدا بررسی شد.'})
        return {'output': output.name, 'reused': False}
    finally:
        temporary.unlink(missing_ok=True)
        await file.close()


@router.post('/projects/{project_id}/resume')
async def resume_stopped_project(request: Request, project_id: str, body: ResumeRequest | None = None):
    confirmed=bool(body and body.retry_confirmed)
    from app import credits
    await credits.gate(_user(request))
    try: return await asyncio.to_thread(resume_project, project_id, _user(request),retry_confirmed=confirmed)
    except KeyError: raise HTTPException(404, 'project not found')
    except ValueError as exc: raise HTTPException(409, str(exc))


class AcceptOutputRequest(BaseModel):
    candidate: str


@router.post('/projects/{project_id}/accept-output')
async def accept_output(request: Request, project_id: str, body: AcceptOutputRequest):
    user = _user(request)
    try:
        project = await repo.get_project(project_id, user)
    except KeyError:
        raise HTTPException(404, 'project not found')
    if project['engine'] != 'talking':
        raise HTTPException(409, 'No reviewable talking output')
    from app import talking_reel
    job = jobstore.get(project.get('external_ref'))
    state = talking_reel.load(job.dir) if job else {}
    candidate = state.get('candidate_output')
    if not candidate or candidate != body.candidate or state.get('status') not in {'error', 'done', 'awaiting_confirmation'}:
        raise HTTPException(409, 'Output changed or rendering is still active')
    path = (job.dir / candidate).resolve()
    if not path.is_relative_to((job.dir / 'exports').resolve()) or not path.is_file():
        raise HTTPException(404, 'output not found')
    report = state.get('creative_review') or {}
    if not report:
        raise HTTPException(409, 'No quality review to override')
    # Preserve the reviewer verdict. User acceptance is not a fabricated QC pass.
    state.update(output=candidate, status='done', stage='', message='', progress=100,
                 quality_accepted_by_user=True)
    talking_reel.save(job.dir, state)
    await sync_conversation(project['conversation_id'], user)
    await repo.add_message(project['conversation_id'], user, 'assistant',
        'خروجی موجود با تأیید شما تحویل شد؛ نتیجهٔ بازبینی کیفیت حفظ شده و رندر مجدد انجام نشد.')
    return {'accepted': True}


@router.get("/projects/{project_id}/output")
async def project_output(request: Request, project_id: str, candidate: bool = False, file: str | None = None):
    user = _user(request)
    try: project = await repo.get_project(project_id, user)
    except KeyError: raise HTTPException(404, "project not found")
    ref = project.get("external_ref")
    path = None
    if project["engine"] == "localize" and ref:
        from app import localize
        state = localize.load(ref)
        path = localize.LOCALIZE_ROOT / ref / state.get("output", "")
        if file:
            if not _VERSION_FILES["localize"][1].fullmatch(file):
                raise HTTPException(404, 'version not found')
            path = localize.LOCALIZE_ROOT / ref / "exports" / file
    elif project["engine"] == "talking" and ref:
        from app import talking_reel
        job = jobstore.get(ref); state = talking_reel.load(job.dir) if job else {}
        relative = state.get('candidate_output') if candidate else state.get('output')
        if file:
            if not re.fullmatch(r'talking_reel_v[0-9]+\.mp4', file):
                raise HTTPException(404, 'version not found')
            relative = 'exports/' + file
        path = (job.dir / relative).resolve() if job and relative else None
        if path and not path.is_relative_to((job.dir / 'exports').resolve()):
            raise HTTPException(404, 'output not found')
    elif project["engine"] == "motion" and ref:
        job = jobstore.get(ref)
        name = job.render.output if job else None
        if file and job:                                   # one earlier version (the chat keeps each run's own video)
            if not _VERSION_FILES["motion"][1].fullmatch(file):
                raise HTTPException(404, 'version not found')
            name = file
        path = job.dir / "exports" / name if job and name else None
    if path is None: raise HTTPException(404, "output is not ready")
    from app.media_archive import serve
    from app import output_names
    hook = ""
    if project["engine"] == "talking" and ref:
        try:
            from app import talking_reel
            hook = talking_reel.load(job.dir).get("hook") or ""
        except Exception:
            hook = ""
    version = int((re.search(r"_v(\d+)\.mp4$", path.name) or [0, 0])[1] or 0)
    shown = await asyncio.to_thread(lambda: output_names.filename(path.name, hook, project.get("title"), version=version))
    return await asyncio.to_thread(serve, request, path, user, media_type="video/mp4", filename=shown)


@router.get('/projects/{project_id}/outputs')
async def project_outputs(request: Request, project_id: str):
    try: project = await repo.get_project(project_id, _user(request))
    except KeyError: raise HTTPException(404, 'project not found')
    job = jobstore.get(project.get('external_ref')) if project['engine'] == 'talking' else None
    if not job: return []
    from app.media_archive import media_paths
    files = [p for p in media_paths(job.dir / 'exports', 'talking_reel_v*.mp4', _user(request))
             if re.fullmatch(r'talking_reel_v[0-9]+\.mp4', p.name)
             and p.resolve().is_relative_to((job.dir/'exports').resolve())]
    return [{'file': p.name, 'version': int(re.search(r'_v([0-9]+)', p.name)[1])}
            for p in sorted(files, key=lambda p: int(re.search(r'_v([0-9]+)', p.name)[1]))]


class DesignChoiceBody(BaseModel):
    choice: str = ""
    text: str = Field("", max_length=1500)


@router.post("/projects/{project_id}/design-choice")
async def choose_design(request: Request, project_id: str, body: DesignChoiceBody):
    """The person's answer to «which look?»: one of the pictured looks, and/or their own words about the look. The video's scenes are designed from it."""
    from creative import design_styles as styles
    user = _user(request)
    try: project = await repo.get_project(project_id, user)
    except KeyError: raise HTTPException(404, "project not found")
    state = project.get("state") or {}
    question = state.get("design_question")
    if not question:
        raise HTTPException(409, "no design question is waiting for an answer")
    options = {item["key"]: item for item in (state.get("design_proposal") or {}).get("options", [])}
    text = body.text.strip()
    if body.choice not in options and not text:
        raise HTTPException(400, "choose one of the looks or describe the look you want")
    option = styles.StyleOption.model_validate(options[body.choice if body.choice in options else question.get("recommended")])
    job = jobstore.get(project["external_ref"]) if project.get("external_ref") else None
    if not job: raise HTTPException(404, "render job not found")
    choice = {"key": option.key, "name": option.name, "direction": styles.direction_text(option, text), "palette": option.palette.model_dump(), "text": text}
    (job.dir / "design_choice.json").write_text(json.dumps(choice, ensure_ascii=False))
    new_state = {k: v for k, v in state.items() if k != "design_question"}
    new_state.update(design_resolved=True, design_choice={"key": option.key, "name": option.name, "text": text})
    await repo.update_project(project_id, user, status="running", state=new_state)
    said = (f"سبک «{option.name}» انتخاب شد" if body.choice in options else "طراحی با توضیح شما انجام می‌شود") + (f"؛ توضیح شما: {text}" if text else "")
    await repo.emit(project["conversation_id"], "tool.progress", {"project_id": project_id, "engine": "motion", "status": "running", "stage": "choosing design style", "progress": None, "message": said})
    return {"ok": True}


@router.get("/projects/{project_id}/job-files/{name:path}")
async def project_job_file(request: Request, project_id: str, name: str):
    """A picture, narration or clip the project's job has prepared (read-only; only listed media types, never hidden files)."""
    from app.studio_assets import SERVABLE
    try: project = await repo.get_project(project_id, _user(request))
    except KeyError: raise HTTPException(404, "project not found")
    job = jobstore.get(project["external_ref"]) if project["engine"] in {"motion", "talking"} and project.get("external_ref") else None      # a talking reel's panel previews are served too
    if not job: raise HTTPException(404, "render job not found")
    path = (job.dir / name).resolve()
    if job.dir.resolve() not in path.parents or not path.is_file() or path.suffix.lower() not in SERVABLE or path.name.startswith("."):
        raise HTTPException(404, "file not found")
    return FileResponse(path)


@router.get("/projects/{project_id}/assets/{index}")
async def project_asset(request: Request, project_id: str, index: int):
    try: project = await repo.get_project(project_id, _user(request))
    except KeyError: raise HTTPException(404, "project not found")
    assets = project.get("state", {}).get("source_assets") or []
    if index < 0 or index >= len(assets): raise HTTPException(404, "asset not found")
    path = Path(assets[index]).resolve()
    allowed = [
        (ROOT / re.sub(r"[^A-Za-z0-9_-]", "_", _user(request))).resolve(),
        (Path(settings.JOBS_DIR).expanduser()).resolve(),
    ]
    if not any(path.is_relative_to(root) for root in allowed) or not path.is_file():
        raise HTTPException(404, "asset not found")
    return FileResponse(path)


@router.get("/tools")
def tools(): return list_tools()


@router.get("/capabilities")
def capabilities():
    from brain.media_provider import list_providers
    from engine.talking_reel import style_list
    return {"engines": ["localize", "talking", "motion"], "talking_styles": style_list(),
            "media_providers": list_providers(), "aspect_ratios": {"localize": ["source"], "talking": ["9:16"], "motion": ["9:16"]},
            "live_events": "sse", "status_voice": True, "cancel": {"localize": True, "talking": True, "motion": False}}


@router.get('/projects/{project_id}/outputs')
async def project_outputs(request: Request, project_id: str):
    try: project = await repo.get_project(project_id, _user(request))
    except KeyError: raise HTTPException(404, 'project not found')
    job = jobstore.get(project.get('external_ref')) if project['engine'] == 'talking' else None
    if not job: return []
    from app.media_archive import media_paths
    files = [p for p in media_paths(job.dir / 'exports', 'talking_reel_v*.mp4', _user(request))
             if re.fullmatch(r'talking_reel_v[0-9]+\.mp4', p.name)
             and p.resolve().is_relative_to((job.dir/'exports').resolve())]
    return [{'file': p.name, 'version': int(re.search(r'_v([0-9]+)', p.name)[1])}
            for p in sorted(files, key=lambda p: int(re.search(r'_v([0-9]+)', p.name)[1]))]



# -- Creative Plan ---------------------------------------------------------------------------------

class PlanApproval(BaseModel):
    version_id: str = Field(min_length=8, max_length=64)


class PlanEdit(BaseModel):
    version_id: str = Field(min_length=8, max_length=64)
    edits: dict = Field(min_length=1, max_length=20)


@router.post('/projects/{project_id}/plan/approve')
async def approve_project_plan(request: Request, project_id: str, body: PlanApproval):
    from app.creative_plan import PlanError
    from app.studio_orchestrator import approve_plan
    try:
        return _public_project(await approve_plan(project_id, _user(request), body.version_id))
    except KeyError: raise HTTPException(404, 'project not found')
    except (PlanError, ValueError) as exc: raise HTTPException(409, str(exc))


@router.patch('/projects/{project_id}/plan')
async def edit_project_plan(request: Request, project_id: str, body: PlanEdit):
    from app.creative_plan import PlanError
    from app.studio_orchestrator import edit_plan
    try:
        return _public_project(await edit_plan(project_id, _user(request), body.version_id, body.edits))
    except KeyError: raise HTTPException(404, 'project not found')
    except PlanError as exc: raise HTTPException(422, str(exc))
    except ValueError as exc: raise HTTPException(409, str(exc))


@router.get('/projects/{project_id}/plan/frames/{folder}/{name}')
async def plan_frame(request: Request, project_id: str, folder: str, name: str):
    """Concept mockups for the plan; only files under the owned job's plan_frames folder are served."""
    try: project = await repo.get_project(project_id, _user(request))
    except KeyError: raise HTTPException(404, 'project not found')
    if not re.fullmatch(r'[0-9a-f]{16}', folder) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}\.jpg', name):
        raise HTTPException(404, 'frame not found')
    job = jobstore.get(project.get('external_ref')) if project['engine'] == 'talking' else None
    if not job: raise HTTPException(404, 'frame not found')
    root = (job.dir / 'plan_frames').resolve()
    path = (root / folder / name).resolve()
    if not path.is_relative_to(root) or not path.is_file(): raise HTTPException(404, 'frame not found')
    return FileResponse(path, media_type='image/jpeg', headers={'Cache-Control': 'private, max-age=86400'})


# -- Brand profile ---------------------------------------------------------------------------------

class ProfileUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    tagline: str | None = Field(default=None, max_length=200)
    cta: str | None = Field(default=None, max_length=200)
    accent_color: str | None = Field(default=None, pattern=r'^#[0-9A-Fa-f]{6}$')
    caption_font: Literal['default', 'Vazirmatn'] | None = None
    logo_motion: Literal['pop', 'fade', 'slide', 'none'] | None = None


@router.get('/profile')
async def get_profile(request: Request):
    from app import brand_profile
    return brand_profile.load(_user(request))


@router.put('/profile')
async def put_profile(request: Request, body: ProfileUpdate):
    from app import brand_profile
    return brand_profile.update(_user(request), body.model_dump(exclude_none=True))


@router.post('/profile/logo')
async def put_profile_logo(request: Request, file: UploadFile = File(...)):
    from tempfile import NamedTemporaryFile
    from PIL import Image, UnidentifiedImageError
    from app import brand_profile
    if Path(file.filename or '').suffix.lower() not in IMAGE_EXTENSIONS:
        raise HTTPException(422, 'Upload a PNG, JPG or WebP logo')
    data = await file.read(MAX_BYTES['image'] + 1)
    if len(data) > MAX_BYTES['image']: raise HTTPException(413, 'Logo is too large')
    with NamedTemporaryFile(suffix=Path(file.filename).suffix.lower()) as tmp:
        tmp.write(data); tmp.flush()
        try:
            with Image.open(tmp.name) as image: image.verify()
            return brand_profile.save_logo(_user(request), Path(tmp.name))
        except (UnidentifiedImageError, OSError): raise HTTPException(422, 'The file is not a valid image')


@router.get('/profile/logo')
async def get_profile_logo(request: Request):
    from app import brand_profile
    path = brand_profile.logo_path(_user(request))
    if not path: raise HTTPException(404, 'no logo')
    return FileResponse(path, media_type='image/png')


# -- Project Document (timeline) -------------------------------------------------------------------

@router.get('/projects/{project_id}/document')
async def project_document(request: Request, project_id: str):
    """The project's timeline, built from the exact render plan of its engine; read-only except captions (talking)."""
    try: project = await repo.get_project(project_id, _user(request))
    except KeyError: raise HTTPException(404, 'project not found')
    from app import project_document as documents
    engine, ref = project['engine'], project.get('external_ref')
    if not ref: raise HTTPException(409, 'The timeline appears once the project has started')
    try:
        if engine == 'talking':
            job = jobstore.get(ref)
            if not job: raise HTTPException(404, 'render job not found')
            from app import talking_reel
            if not talking_reel.load(job.dir).get('analysis_ready'):
                raise HTTPException(409, 'The timeline appears once the video has been analysed')
            document = await asyncio.to_thread(documents.talking_document, job.dir, job.dir / 'raw' / job.raw_name)
            plan = project['state'].get('plan') or {}
            versions = plan.get('versions') or []
            latest = versions[-1]['n'] if versions else None
            document['basis'] = {'plan_version': latest, 'rendered_version': plan.get('last_approved_n'),
                                 'workflow': project['state'].get('workflow'),
                                 'synced': latest is not None and latest == plan.get('last_approved_n')}
        elif engine == 'localize':
            document = await asyncio.to_thread(documents.localize_document, ref)
        elif engine == 'motion':
            job = jobstore.get(ref)
            if not job: raise HTTPException(404, 'render job not found')
            document = await asyncio.to_thread(documents.motion_document, job)
        else:
            raise HTTPException(409, 'No timeline for this kind of project')
    except FileNotFoundError:
        raise HTTPException(404, 'project files not found')
    except ValueError as exc:
        raise HTTPException(409, str(exc))
    return document


class TimelineOp(BaseModel):
    model_config = {"extra": "forbid"}
    id: str = Field(min_length=3, max_length=40)
    text: str | None = Field(default=None, max_length=400)
    start: float | None = None
    end: float | None = None
    deleted: bool | None = None
    reset: bool | None = None
    x: float | None = None
    y: float | None = None
    scale: float | None = None
    color: str | None = Field(default=None, max_length=7)


class TimelineEdit(BaseModel):
    version_id: str = Field(min_length=8, max_length=64)
    ops: list[TimelineOp] = Field(min_length=1, max_length=50)


@router.patch('/projects/{project_id}/timeline')
async def edit_project_timeline(request: Request, project_id: str, body: TimelineEdit):
    from app.creative_plan import PlanError
    from app.studio_orchestrator import edit_timeline
    try:
        return _public_project(await edit_timeline(project_id, _user(request), body.version_id,
                                                    [op.model_dump(exclude_none=True) for op in body.ops]))
    except KeyError: raise HTTPException(404, 'project not found')
    except PlanError as exc: raise HTTPException(422, str(exc))
    except ValueError as exc: raise HTTPException(409, str(exc))


# -- Upper-panel pictures (styles 2 and 3) -----------------------------------------------------------

class PictureOp(BaseModel):
    model_config = {"extra": "forbid"}
    slot: int = Field(ge=0, le=9999)
    source: Literal["upload", "library", "ai", "hidden"] | None = None
    media: str | None = Field(default=None, max_length=80)
    library: str | None = Field(default=None, max_length=220)
    visual: str | None = Field(default=None, max_length=700)
    label: str | None = Field(default=None, max_length=80)
    reset: bool | None = None


class PictureEdit(BaseModel):
    version_id: str = Field(min_length=8, max_length=64)
    ops: list[PictureOp] = Field(min_length=1, max_length=20)


@router.patch('/projects/{project_id}/pictures')
async def edit_project_pictures(request: Request, project_id: str, body: PictureEdit):
    from app.creative_plan import PlanError
    from app.studio_orchestrator import edit_pictures
    try:
        return _public_project(await edit_pictures(project_id, _user(request), body.version_id,
                                                    [op.model_dump(exclude_none=True) for op in body.ops]))
    except KeyError: raise HTTPException(404, 'project not found')
    except PlanError as exc: raise HTTPException(422, str(exc))
    except ValueError as exc: raise HTTPException(409, str(exc))


@router.post('/projects/{project_id}/media', status_code=201)
async def upload_project_picture(request: Request, project_id: str, file: UploadFile = File(...)):
    """Add a picture of the user's own to a talking project (the folder styles 2 and 3 already read uploads from)."""
    import hashlib
    from PIL import Image, UnidentifiedImageError
    from app import talking_reel
    try: project = await repo.get_project(project_id, _user(request))
    except KeyError: raise HTTPException(404, 'project not found')
    job = jobstore.get(project.get('external_ref')) if project['engine'] == 'talking' else None
    if not job: raise HTTPException(404, 'project not found')
    suffix = Path(file.filename or '').suffix.lower()
    if suffix not in {'.png', '.jpg', '.jpeg', '.webp'}: raise HTTPException(422, 'Upload a PNG, JPG or WebP picture')
    data = await file.read(MAX_BYTES['image'] + 1)
    if not data or len(data) > MAX_BYTES['image']: raise HTTPException(413 if data else 422, 'Picture is empty or too large')
    name = f"upload_{hashlib.sha256(data).hexdigest()[:16]}{suffix}"
    folder = job.dir / talking_reel.MEDIA_DIR
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / name
    if not target.is_file():
        temporary = folder / f".{name}.part"
        temporary.write_bytes(data)
        try:
            with Image.open(temporary) as image: image.verify()
        except (UnidentifiedImageError, OSError):
            temporary.unlink(missing_ok=True); raise HTTPException(422, 'The file is not a valid image')
        temporary.replace(target)
    return {'name': name, 'size': len(data)}


@router.get('/projects/{project_id}/pictures/{slot}')
async def project_picture(request: Request, project_id: str, slot: int):
    """The picture the renderer will use for a slot (404 while it is still to be generated)."""
    from app import talking_reel
    try: project = await repo.get_project(project_id, _user(request))
    except KeyError: raise HTTPException(404, 'project not found')
    job = jobstore.get(project.get('external_ref')) if project['engine'] == 'talking' else None
    if not job: raise HTTPException(404, 'picture not found')
    try:
        planned = await asyncio.to_thread(talking_reel.plan_render, job.dir, job.dir / 'raw' / job.raw_name, prepare_media=False)
    except ValueError:
        raise HTTPException(404, 'picture not found')
    item = next((s for s in planned.slots if int(s['i']) == slot), None)
    path = Path(item['file']).resolve() if item and item.get('file') else None
    allowed = [job.dir.resolve(), (talking_reel.PROJECT_ROOT / 'assets').resolve()]
    if not path or not path.is_file() or not any(path.is_relative_to(root) for root in allowed):
        raise HTTPException(404, 'picture not found')
    return FileResponse(path, headers={'Cache-Control': 'private, max-age=300'})


@router.get('/library/pictures')
async def library_pictures(request: Request):
    from app import talking_reel
    return [{'path': item['path'], 'name': item.get('filename') or Path(item['path']).name, 'tags': (item.get('tags') or [])[:6]}
            for item in talking_reel._library_pictures()][:200]


# -- Editing preview (the plan rendered without captions) -------------------------------------------

async def _talking_job(request: Request, project_id: str):
    try: project = await repo.get_project(project_id, _user(request))
    except KeyError: raise HTTPException(404, 'project not found')
    job = jobstore.get(project.get('external_ref')) if project['engine'] == 'talking' else None
    if not job: raise HTTPException(404, 'talking project not found')
    return job


async def _clean_base_target(request: Request, project_id: str):
    """("talking", job) or ("localize", project id): the project whose caption-free preview is asked for."""
    try: project = await repo.get_project(project_id, _user(request))
    except KeyError: raise HTTPException(404, 'project not found')
    if project['engine'] == 'localize' and project.get('external_ref'):
        return 'localize', project['external_ref']
    job = jobstore.get(project.get('external_ref')) if project['engine'] == 'talking' else None
    if not job: raise HTTPException(404, 'talking project not found')
    return 'talking', job


@router.post('/projects/{project_id}/clean-base')
async def start_clean_base(request: Request, project_id: str):
    """Start (once) the caption-free render the timeline edits captions on; returns its status.
    Localize builds it from voice clips already made and never asks the voice service for anything."""
    import asyncio
    kind, target = await _clean_base_target(request, project_id)
    if kind == 'localize':
        from app import localize_clean_base
        return await asyncio.to_thread(localize_clean_base.ensure, target)
    from app import clean_base
    return await asyncio.to_thread(clean_base.ensure, target.dir, target.dir / 'raw' / target.raw_name)


@router.get('/projects/{project_id}/clean-base')
async def clean_base_status(request: Request, project_id: str, key: str | None = None):
    """Status as JSON; with ``key`` the video file itself."""
    import asyncio
    kind, target = await _clean_base_target(request, project_id)
    if kind == 'localize':
        from app import localize_clean_base as module
        if key:
            path = module.path_for(target, key)
            if not path: raise HTTPException(404, 'preview is not ready')
            return FileResponse(path, media_type='video/mp4')
        return await asyncio.to_thread(module.status, target)
    from app import clean_base
    if key:
        path = clean_base.path_for(target.dir, key)
        if not path: raise HTTPException(404, 'preview is not ready')
        return FileResponse(path, media_type='video/mp4')
    return await asyncio.to_thread(clean_base.status, target.dir, target.dir / 'raw' / target.raw_name)


class CaptionLookOp(BaseModel):
    model_config = {"extra": "forbid"}
    id: str = Field(min_length=3, max_length=40, pattern=r'^caption:l\d{1,4}:\d{1,3}$')
    reset: bool | None = None
    x: float | None = None
    y: float | None = None
    scale: float | None = None
    color: str | None = Field(default=None, max_length=7)


class CaptionLookEdit(BaseModel):
    ops: list[CaptionLookOp] = Field(min_length=1, max_length=50)


@router.patch('/projects/{project_id}/localize-captions')
async def edit_localize_captions(request: Request, project_id: str, body: CaptionLookEdit):
    """Where Localize captions sit on the frame (position, size, colour). Saved on the project; it starts no render
    and no voice generation, and the video is marked as needing a re-render."""
    import asyncio
    try: project = await repo.get_project(project_id, _user(request))
    except KeyError: raise HTTPException(404, 'project not found')
    if project['engine'] != 'localize' or not project.get('external_ref'):
        raise HTTPException(404, 'localize project not found')
    from app import localize as store
    try:
        await asyncio.to_thread(store.set_caption_looks, project['external_ref'], [op.model_dump(exclude_none=True) for op in body.ops])
    except KeyError: raise HTTPException(404, 'project not found')
    except ValueError as exc: raise HTTPException(409 if 'busy' in str(exc) else 422, str(exc))
    return {'ok': True}


@router.get('/fonts/{name}')
async def caption_font_file(name: str):
    """A caption font the renders use, so the timeline draws captions with the same letters."""
    from app import fonts
    path = fonts.path_for(name)
    if not path: raise HTTPException(404, 'font not found')
    return FileResponse(path, media_type='font/ttf' if path.suffix.lower() == '.ttf' else 'font/otf',
                        headers={'Cache-Control': 'public, max-age=86400'})


@router.get('/music')
async def music_library():
    """The bundled music beds a talking project can choose from."""
    from app import talking_reel
    return talking_reel.music_library()


@router.get('/music/{name}')
async def music_file(name: str):
    from app import talking_reel
    entry = next((m for m in talking_reel.music_library() if m['path'].rsplit('/', 1)[-1] == name), None)
    path = talking_reel.resolve_music(entry['path']) if entry else None
    if not path: raise HTTPException(404, 'music not found')
    return FileResponse(path, headers={'Cache-Control': 'public, max-age=86400'})


# -- Long-video content discovery ---------------------------------------------------------------------

def _discovery_dir(request: Request, analysis_id: str):
    from app import long_video
    try:
        return long_video.locate(analysis_id, _user(request))
    except KeyError:
        raise HTTPException(404, "analysis not found")


@router.get("/conversations/{conversation_id}/discovery")
async def conversation_discovery(request: Request, conversation_id: str):
    from app import long_video
    try:
        conversation = await repo.get_conversation(conversation_id, _user(request))
    except KeyError:
        raise HTTPException(404, "conversation not found")
    pointer = (conversation.get("state") or {}).get("discovery")
    if not pointer:
        return {"analysis": None}
    directory = _discovery_dir(request, pointer["analysis_id"])
    return {"analysis": await asyncio.to_thread(long_video.view, directory)}


@router.get("/discovery/{analysis_id}")
async def discovery_view(request: Request, analysis_id: str):
    from app import long_video
    return await asyncio.to_thread(long_video.view, _discovery_dir(request, analysis_id))


@router.get("/discovery/{analysis_id}/transcript")
async def discovery_transcript(request: Request, analysis_id: str, offset: int = 0, limit: int = 200, kind: str = "enhanced"):
    directory = _discovery_dir(request, analysis_id)
    source = directory / ("transcript.json" if kind == "enhanced" else "raw.json")
    if not source.is_file():
        return {"version": None, "total": 0, "segments": []}
    data = json.loads(source.read_text())
    segments = data["segments"][max(0, offset):max(0, offset) + max(1, min(limit, 500))]
    keep = ("id", "start", "end", "text", "enhanced_text", "flags", "uncertain", "confidence", "language", "speaker")
    return {"version": data.get("version"), "kind": kind, "total": len(data["segments"]), "segments": [{k: s.get(k) for k in keep if k in s} for s in segments]}


@router.post("/discovery/{analysis_id}/resume")
async def discovery_resume(request: Request, analysis_id: str):
    from app import long_video
    directory = _discovery_dir(request, analysis_id)
    from app import credits
    await credits.gate(_user(request))
    long_video.start(directory)
    return {"resumed": True}


@router.post("/discovery/{analysis_id}/stop")
async def discovery_stop(request: Request, analysis_id: str):
    from app import long_video
    _discovery_dir(request, analysis_id)
    long_video.stop(analysis_id)
    return {"stopping": True}


class CandidateEdit(BaseModel):
    model_config = {"extra": "forbid"}
    title: str | None = Field(default=None, max_length=300)
    hook: str | None = Field(default=None, max_length=500)
    summary: str | None = Field(default=None, max_length=600)
    category: str | None = Field(default=None, max_length=40)
    hidden: bool | None = None
    ranges: list[list[float]] | None = Field(default=None, max_length=6)


@router.patch("/discovery/{analysis_id}/candidates/{candidate_id}")
async def discovery_edit(request: Request, analysis_id: str, candidate_id: str, body: CandidateEdit):
    from app import long_video
    directory = _discovery_dir(request, analysis_id)
    try:
        return await asyncio.to_thread(long_video.edit_candidate, directory, candidate_id, body.model_dump(exclude_none=True))
    except KeyError:
        raise HTTPException(404, "candidate not found")
    except ValueError as exc:
        raise HTTPException(422, str(exc))


@router.post("/discovery/{analysis_id}/candidates/{candidate_id}/start")
async def discovery_start_candidate(request: Request, analysis_id: str, candidate_id: str):
    from app import long_video
    directory = _discovery_dir(request, analysis_id)
    try:
        return await asyncio.to_thread(long_video.start_candidate, directory, candidate_id)
    except KeyError:
        raise HTTPException(404, "candidate not found")
    except Exception as exc:
        raise HTTPException(500, f"ساخت چت تدوین انجام نشد: {str(exc)[:200]}")


class MoreRequest(BaseModel):
    model_config = {"extra": "forbid"}
    focus: str = Field(default="", max_length=300)


@router.post("/discovery/{analysis_id}/more")
async def discovery_more(request: Request, analysis_id: str, body: MoreRequest):
    from app import long_video
    directory = _discovery_dir(request, analysis_id)
    try:
        long_video.request_more(directory, body.focus or "محتوای مستقل دیگری که قبلاً پیشنهاد نشده")
    except ValueError as exc:
        raise HTTPException(409, str(exc))
    return {"started": True}


def _candidate(directory, candidate_id: str):
    from app import long_video
    analysis = long_video.load(directory)
    cand = next((c for c in analysis["candidates"] if c["id"] == candidate_id), None)
    if cand is None:
        raise HTTPException(404, "candidate not found")
    return analysis, cand


@router.get("/discovery/{analysis_id}/candidates/{candidate_id}/thumb")
async def discovery_thumb(request: Request, analysis_id: str, candidate_id: str):
    from app import long_video
    directory = _discovery_dir(request, analysis_id)
    analysis, cand = _candidate(directory, candidate_id)
    path = await asyncio.to_thread(long_video.thumbnail, directory, cand, Path(analysis["source_path"]))
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})


@router.get("/discovery/{analysis_id}/candidates/{candidate_id}/preview")
async def discovery_preview(request: Request, analysis_id: str, candidate_id: str):
    from app import long_video
    directory = _discovery_dir(request, analysis_id)
    analysis, cand = _candidate(directory, candidate_id)
    path = await asyncio.to_thread(long_video.preview, directory, cand, Path(analysis["source_path"]))
    return FileResponse(path, media_type="video/mp4")


# -- Motion graphics -----------------------------------------------------------------------------------

def _motion_dir(request: Request, motion_id: str):
    from app import motion_graphic
    try:
        return motion_graphic.locate(motion_id, _user(request))
    except KeyError:
        raise HTTPException(404, "motion graphic not found")


class MotionChange(BaseModel):
    change: str = Field(min_length=2, max_length=3000)


@router.post("/conversations/{conversation_id}/stop")
async def stop_conversation(request: Request, conversation_id: str):
    """The Stop button: cancel whatever this chat is working on."""
    from app.studio_orchestrator import request_stop
    try:
        return await asyncio.to_thread(request_stop, conversation_id, _user(request))
    except KeyError:
        raise HTTPException(404, "conversation not found")


@router.post("/conversations/{conversation_id}/credit-resume")
async def credit_resume(request: Request, conversation_id: str):
    """«ادامه» on a chat that stopped because the credit ran out (a top-up continues it by itself; this is for when that did not happen)."""
    from app import credit_stop, credits
    await credits.gate(_user(request))
    try: await repo.get_conversation(conversation_id, _user(request), message_limit=1)
    except KeyError: raise HTTPException(404, "conversation not found")
    return {"resumed": await asyncio.to_thread(credit_stop.resume, _user(request), conversation_id)}


@router.get("/conversations/{conversation_id}/motion")
async def conversation_motion(request: Request, conversation_id: str):
    from app import motion_graphic
    try:
        conversation = await repo.get_conversation(conversation_id, _user(request))
    except KeyError:
        raise HTTPException(404, "conversation not found")
    pointer = (conversation.get("state") or {}).get("motion")
    if not pointer:
        return {"motion": None}
    return {"motion": await asyncio.to_thread(motion_graphic.view, _motion_dir(request, pointer["motion_id"]))}


@router.get("/motion/{motion_id}")
async def motion_view(request: Request, motion_id: str):
    from app import motion_graphic
    return await asyncio.to_thread(motion_graphic.view, _motion_dir(request, motion_id))


@router.get("/motion/{motion_id}/snapshot/{n}")
async def motion_snapshot(request: Request, motion_id: str, n: int):
    directory = _motion_dir(request, motion_id)
    path = directory / "snapshots" / f"{int(n)}.jpg"
    if not path.is_file():
        raise HTTPException(404, "snapshot not ready")
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=600"})


@router.get("/motion/{motion_id}/step-media")
async def motion_step_media(request: Request, motion_id: str, path: str):
    """A picture or clip a step of this film made (a character pose, a scene clip), from the chat's own folder; only its media folders are served."""
    directory = _motion_dir(request, motion_id)
    chat = directory.parent.parent.resolve()
    target = (chat / path).resolve()
    if (not str(target).startswith(str(chat) + "/") or target.relative_to(chat).parts[0] not in ("character", "motion")
            or target.suffix.lower() not in {".jpg", ".jpeg", ".png", ".webp", ".mp4"} or not target.is_file()):
        raise HTTPException(404, "media not found")
    kind = {".mp4": "video/mp4", ".png": "image/png", ".webp": "image/webp"}.get(target.suffix.lower(), "image/jpeg")
    return FileResponse(target, media_type=kind, headers={"Cache-Control": "private, max-age=3600"})


@router.get("/motion/{motion_id}/editable")
async def motion_editable(request: Request, motion_id: str):
    """(Declared before the generic /{kind} file route, which would otherwise answer 404 for it.) Everything this motion graphic lets the person change, read from the project (fields, current values, accepted options, what each costs)."""
    from app import motion_edit, motion_graphic
    directory = _motion_dir(request, motion_id)
    record = await asyncio.to_thread(motion_graphic.load, directory)
    try:
        return await asyncio.to_thread(motion_edit.editable, directory, record)
    except (OSError, ValueError, KeyError):
        return {"groups": [], "busy": record["status"] in motion_graphic.ACTIVE, "version": record.get("current"), "reason": "The plan is not ready yet."}


@router.get("/motion/{motion_id}/{kind}")
async def motion_media(request: Request, motion_id: str, kind: str, v: Optional[int] = None):
    from app import motion_graphic
    if kind not in {"video", "thumb", "source", "voice"}:
        raise HTTPException(404, "unknown file")
    try:
        path = await asyncio.to_thread(motion_graphic.media_path, _motion_dir(request, motion_id), kind, v,
                                       restore_media=False)
    except KeyError:
        raise HTTPException(404, "file not ready")
    media_type = {"video": "video/mp4", "thumb": "image/jpeg", "source": "text/html", "voice": "audio/mpeg"}[kind]
    headers = {"Cache-Control": "private, max-age=3600"}
    if kind == "video":
        from app.media_archive import serve

        return await asyncio.to_thread(serve, request, path, _user(request),
                                       media_type=media_type, inline_name="motion-graphic.mp4")
    if kind == "source":
        headers["Content-Disposition"] = 'inline; filename="motion-graphic.html"'
    return FileResponse(path, media_type=media_type, headers=headers)


class MotionEditBody(BaseModel):
    changes: dict = Field(min_length=1, max_length=80)


@router.post("/motion/{motion_id}/edit")
async def motion_edit_apply(request: Request, motion_id: str, body: MotionEditBody):
    from app import motion_edit, motion_graphic
    directory = _motion_dir(request, motion_id)
    try:
        return await asyncio.to_thread(motion_graphic.edit, directory, body.changes)
    except motion_edit.EditError as exc:
        raise HTTPException(422, str(exc))
    except RuntimeError:
        raise HTTPException(409, "already running")
    except (OSError, ValueError, KeyError):
        raise HTTPException(409, "The plan is not ready yet.")


@router.post("/motion/{motion_id}/stop")
async def motion_stop(request: Request, motion_id: str):
    from app import motion_graphic
    motion_graphic.stop(_motion_dir(request, motion_id))
    return {"ok": True}


@router.post("/motion/{motion_id}/retry")
async def motion_retry(request: Request, motion_id: str):
    from app import motion_graphic
    directory = _motion_dir(request, motion_id)
    record = await asyncio.to_thread(motion_graphic.load, directory)
    if record["status"] in motion_graphic.ACTIVE:
        raise HTTPException(409, "already running")
    from app import credits
    await credits.gate(_user(request))
    await asyncio.to_thread(motion_graphic.start, directory, change=record.get("pending_change") or "")
    return {"ok": True}


@router.post("/motion/{motion_id}/revise")
async def motion_revise(request: Request, motion_id: str, body: MotionChange):
    from app import motion_graphic
    directory = _motion_dir(request, motion_id)
    record = await asyncio.to_thread(motion_graphic.load, directory)
    if record["status"] in motion_graphic.ACTIVE:
        raise HTTPException(409, "already running")
    from app import credits
    await credits.gate(_user(request))
    await asyncio.to_thread(motion_graphic.revise, directory, body.change)
    return {"ok": True}


# ── credits: the person's own balance, usage and purchase orders ─────────────────────────────────────

@router.get("/credits")
async def credits_me(request: Request):
    from app import credits
    state = await credits.account(_user(request))
    settings = credits.settings()
    return {**state, "enforce": settings["enforce"], "initial_grant": settings["initial_grant"],
            "exhausted": bool(state["tracked"] and not state["unlimited"] and state["balance"] <= 0),
            "paid": await credits.is_paid(_user(request)), "packages": await credits.packages(active_only=True)}


@router.get("/credits/usage")
async def credits_usage(request: Request, page: int = Query(1, ge=1), size: int = Query(50, ge=1, le=200), kind: str | None = Query(None, max_length=16)):
    """The person's ledger (newest first) plus the totals per chat and per project/video, with titles."""
    from app import credits
    from sqlalchemy import select
    from app.database import AsyncSessionLocal
    from app.models import StudioConversation, StudioProject
    user = _user(request)
    await credits.account(user)
    chats, projects, ledger = await asyncio.gather(credits.chat_usage(user), credits.usage_by(user, "project_id"),
                                                  credits.ledger(user, page, size, kind))
    async with AsyncSessionLocal() as db:
        titles = {r.id: r.title for r in (await db.execute(select(StudioConversation).where(StudioConversation.user_key == user,
                  StudioConversation.id.in_([c["id"] for c in chats] or ["-"])))).scalars()}
        names = {}
        for r in (await db.execute(select(StudioProject).where(StudioProject.user_key == user))).scalars():
            names[r.id] = r.title
            if r.external_ref: names[r.external_ref] = r.title
    for item in chats: item["title"] = titles.get(item["id"])
    for item in projects:
        item["title"] = names.get(item["id"])
        if not item["title"] and item["kind"] == "motion":
            try:
                from app import motion_graphic
                item["title"] = (motion_graphic.load(_motion_dir(request, item["id"])).get("title") or "")[:80] or None
            except Exception:
                item["title"] = None
    return {"chats": chats, "projects": projects, **ledger}


@router.get("/credits/projects/{project_id}")
async def credits_project(request: Request, project_id: str):
    from app import credits
    return await credits.project_breakdown(_user(request), project_id)


class CreditOrderBody(BaseModel):
    package_id: str = Field(min_length=1, max_length=32)


@router.post("/credits/orders", status_code=201)
async def credits_order(request: Request, body: CreditOrderBody):
    """Start buying a package. With Rafiei Pay configured and a priced package the answer carries `payment_url` (send the browser there);
    otherwise the order waits (pending) until an administrator confirms the payment."""
    from app import credits, rafieipay
    user = _user(request)
    try:
        order = await credits.create_order(user, body.package_id)
    except KeyError:
        raise HTTPException(404, "این بسته پیدا نشد.")
    if rafieipay.enabled() and order["price"] > 0:
        try:
            started = await credits.start_payment(order["id"], user, "https://editor.rafiei.co")
        except (rafieipay.PayError, ValueError) as exc:
            log.warning("could not start the payment of order %s: %s", order["id"], exc)
            raise HTTPException(502, "اتصال به درگاه پرداخت برقرار نشد؛ کمی بعد دوباره امتحان کنید.")
        return {**started, "payment": "rafieipay", "message": "در حال انتقال به درگاه پرداخت…"}
    return {**order, "payment": "manual", "message": "سفارش ثبت شد. پرداخت آنلاین برای این بسته فعال نیست؛ پس از تأیید پرداخت توسط مدیر، اعتبار به حساب شما اضافه می‌شود."}


@router.post("/credits/orders/{order_id}/check")
async def credits_order_check(request: Request, order_id: str):
    """After the return from the gateway: the server asks Rafiei Pay and adds the credits if (and only if) the payment is verified."""
    from app import credits
    user = _user(request)
    mine = [o for o in await credits.orders(user) if o["id"] == order_id]
    if not mine:
        raise HTTPException(404, "سفارش پیدا نشد.")
    return await credits.settle_order(order_id)


@router.get("/credits/orders")
async def credits_orders(request: Request):
    from app import credits
    return {"items": await credits.orders(_user(request))}
