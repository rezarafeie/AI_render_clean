"""Work stops when the person's credit runs out, and goes on from the same place after they top up (owner, 2026-12-28).

    exhausted(user, conversation, project)   called by credits.charge when a charge leaves the balance at zero or below: everything this chat is doing is
                                             stopped the way the Stop button does it (every engine keeps its finished steps) and the chat says why
    resume_user(user)                        called when the balance is above zero again: every chat stopped by us continues, once
    resume(user, conversation)               the «ادامه» button of one chat
    waiting(user, conversation)              is this chat stopped for credit?

What was running is kept in a small file next to the conversation (the volume the API and the worker share), so a top-up handled by one process
continues work that the other one stopped."""
from __future__ import annotations

import json
import logging
import os
import threading
import time
import uuid
from pathlib import Path

from app import studio_flags
from app.studio_store import repo, run

log = logging.getLogger(__name__)

NAME = ".credit_stop.json"
UNFINISHED = {"queued", "running", "waiting_job", "waiting_approval"}
NOTE = "اعتبار شما تمام شد و کار همین‌جا متوقف شد. هرچه تا اینجا ساخته شده محفوظ است؛ بعد از خرید اعتبار، کار خودش از همین‌جا ادامه پیدا می‌کند."
BACK = "اعتبار شما شارژ شد؛ کار را از همان‌جا که متوقف شده بود ادامه می‌دهم."
FAILED = "ادامهٔ خودکار انجام نشد. پیشرفت کار محفوظ است؛ دکمهٔ ادامه را بزنید یا بنویسید «ادامه بده»."


def _file(user: str, cid: str) -> Path:
    return studio_flags.conversation_dir(user, cid) / NAME


def waiting(user: str, cid: str) -> bool:
    return _file(user, cid).exists()


def _write(path: Path, value: dict) -> None:
    part = path.with_name(f"{NAME}.{uuid.uuid4().hex[:6]}")
    part.write_text(json.dumps(value, ensure_ascii=False))
    os.replace(part, path)


# ── stopping ─────────────────────────────────────────────────────────────────

def exhausted(user: str, cid: str | None, project: str | None = None) -> None:
    """Never raises and never holds up the call that was just charged: the stop runs on its own thread."""
    if cid and waiting(user, cid):
        return
    threading.Thread(target=_stop_quietly, args=(str(user), cid, project), daemon=True, name="credit-stop").start()


def _stop_quietly(user: str, cid: str | None, project: str | None) -> None:
    try:
        if not cid and project:
            from app import credits
            cid = run(credits.conversation_for_project(project))
        if cid:
            stop(user, cid)
    except KeyError:
        pass                                                   # not a chat of this person (deleted meanwhile)
    except Exception:
        log.exception("work of chat %s could not be stopped for credit", cid)


def _working(conversation: dict, user: str, records: list) -> bool:
    from app.studio_orchestrator import conversation_busy
    if conversation_busy(conversation, user, records):
        return True
    state = conversation.get("state") or {}
    if any(p.get("id") == state.get("current_project_id") and p.get("status") == "running" for p in conversation.get("projects") or []):
        return True
    if state.get("discovery"):
        from app import long_video
        try: return long_video.is_alive(long_video.load(long_video.locate(state["discovery"]["analysis_id"], user)))
        except (KeyError, OSError, ValueError): pass
    return False


def stop(user: str, cid: str) -> bool:
    from app.agents import store
    from app.studio_orchestrator import request_stop
    conversation = run(repo.get_conversation(cid, user))
    records = run(store.runs(cid, user, checked=True))
    if not _working(conversation, user, records):
        return False                                           # the charge was the last step of finished work: nothing to stop, nothing to continue
    path = _file(user, cid)
    path.parent.mkdir(parents=True, exist_ok=True)
    try: os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY))      # one stop per chat, whichever process or thread comes first
    except FileExistsError: return False
    try:
        unfinished = [r for r in records if r["status"] in UNFINISHED]
        talking = studio_flags.busy(user, cid)                 # a Lite message being worked on has no unfinished run of its own
        result = request_stop(cid, user, note=NOTE)
        ids = result["ids"]
        message = None
        if not ids and not unfinished and talking:
            lite = [r for r in records if r["agent_mode"] == "lite" and not r["data"].get("agent")]
            message = lite[-1]["id"] if lite else None
        _write(path, {"cid": cid, "user": user, "at": time.time(), "ids": ids, "message_run": message, "ready": True,
                      "runs": [{"id": r["id"], "status": r["status"]} for r in unfinished]})
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    run(repo.emit(cid, "credits.exhausted", {"message": NOTE}))
    from app import credits
    if credits.can_work_sync(user):                            # topped up in the same second: nobody else will continue it
        resume(user, cid)
    return True


# ── continuing ───────────────────────────────────────────────────────────────

def resume_user(user: str) -> None:
    """In the background: the payment page must not wait for it."""
    threading.Thread(target=_resume_all, args=(str(user),), daemon=True, name="credit-resume").start()


def _resume_all(user: str) -> None:
    from app import studio_store
    for path in sorted((studio_store.ROOT / studio_flags._safe(user)).glob("*/" + NAME)):
        try:
            value = json.loads(path.read_text() or "{}")
            if value.get("ready") and value.get("user") == user:
                resume(user, value["cid"])
            elif not value.get("ready") and time.time() - path.stat().st_mtime > 120:
                path.unlink(missing_ok=True)                   # the process ended while stopping: nothing is known to continue
        except Exception:
            log.exception("chat of %s could not continue after a top-up", path)


def resume(user: str, cid: str) -> bool:
    path = _file(user, cid)
    taken = path.with_name(f".credit_resume.{uuid.uuid4().hex[:8]}")
    try: os.replace(path, taken)                               # whoever moves the file continues the work: never twice
    except FileNotFoundError: return False
    try:
        value = json.loads(taken.read_text() or "{}")
    finally:
        taken.unlink(missing_ok=True)
    run(repo.add_message(cid, user, "assistant", BACK))
    run(repo.emit(cid, "credits.resumed", {"message": BACK}))
    try:
        _continue(user, cid, value)
    except Exception:
        log.exception("chat %s: the stopped work did not continue", cid)
        run(repo.add_message(cid, user, "assistant", FAILED))
    return True


def _continue(user: str, cid: str, value: dict) -> None:
    from app.agents import store
    from app.studio_orchestrator import resume_project
    ids, engine = value.get("ids") or {}, False
    if ids.get("motion_id"):
        from app import motion_graphic
        directory = motion_graphic.locate(ids["motion_id"], user)
        record = motion_graphic.load(directory)
        if record["status"] not in motion_graphic.ACTIVE:
            motion_graphic.start(directory, change=record.get("pending_change") or record.get("running_change") or "")
        engine = True
    if ids.get("analysis_id"):
        from app import long_video
        long_video.start(long_video.locate(ids["analysis_id"], user)); engine = True
    if ids.get("project_id"):
        resume_project(ids["project_id"], user, retry_confirmed=True); engine = True
    generation = studio_flags.generation(user, cid)
    for item in value.get("runs") or []:
        record = run(store.get_run(item["id"], user))
        if record["agent_mode"] == "pro":
            _continue_pro(user, cid, record, generation)
        elif record["agent_mode"] == "medium" or record["data"].get("agent"):
            # Its graph is saved: an agent that was waiting for the film goes on waiting (the film continues above), one that was thinking goes on itself.
            to = item["status"] if item["status"] == "waiting_approval" or (item["status"] == "waiting_job" and engine) else "queued"
            if run(store.update(record["id"], user, status=to, claim={"cancelled", "failed"}, patch={"stopped": False, "stop_generation": generation, "error": None})) and to == "queued":
                _dispatch(record["id"], user)
        elif not engine:
            _again(user, cid, record, generation)
    if value.get("message_run") and not engine:
        _again(user, cid, run(store.get_run(value["message_run"], user)), generation)


def _continue_pro(user: str, cid: str, record: dict, generation: int) -> None:
    """The agent's session keeps everything it did; the next run opens the same session. A message it never received is sent as it was."""
    from app.agents import store
    data = record["data"]
    request = data.get("request") or {}
    if (data.get("managed") or {}).get("sent"):
        persian = any("\u0600" <= c <= "\u06ff" for c in str(request.get("text") or "")) or not str(request.get("text") or "").strip()
        late = [i for i in data.get("late") or [] if isinstance(i, dict)]          # written while the stop was on its way
        text = "\n\n".join([("ادامه بده" if persian else "Continue"), *(str(i.get("text") or "") for i in late)]).strip()
        request = {"text": text, "attachment_ids": [a for i in late for a in i.get("attachment_ids") or []], "raw": request.get("raw")}
    _again(user, cid, {**record, "data": {"request": request}}, generation)


def _again(user: str, cid: str, record: dict, generation: int) -> None:
    from app.agents import store
    fresh = run(store.create_run(cid, user, record["message_id"], record["agent_mode"], record["data"]["request"]))
    run(store.update(fresh["id"], user, patch={"stop_generation": generation}))
    _dispatch(fresh["id"], user)


def _dispatch(run_id: str, user: str) -> None:
    from app.agents.dispatcher import dispatch
    run(dispatch(run_id, user))
