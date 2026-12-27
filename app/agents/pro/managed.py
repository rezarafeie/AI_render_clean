"""EditorGPT Pro on Claude Managed Agents: Anthropic runs the agent and its sandbox, this module connects one session per chat to the studio.

    supervisor()        started with the app: takes queued Pro runs and continues the runs a restart interrupted (from the saved cursor)
    Run                 one message of the person: uploads files, sends the message, follows the session's events, shows them in the chat
                        (reply text live, thinking, tool rows, pictures), bills every model call / MCP generation / runtime, delivers the outputs
    session_log(id)     the session's events for the administrator page

The agent, its model, tools and instructions live in the Claude Console; only ids are here. Every request goes through the relay
(deploy/telegram-api-relay/api/managed.js), because Anthropic refuses this server's own address.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import re
import time
import uuid
from pathlib import Path

import httpx

from app.agents import pro, store
from app.studio_store import repo

log = logging.getLogger(__name__)

AGENT_ID = os.environ.get("ANTHROPIC_AGENT_ID") or "agent_013yshnjCFKF7Tv78zBQgKuh"
ENVIRONMENT_ID = os.environ.get("ANTHROPIC_ENVIRONMENT_ID") or "env_01MUMcrzJdueKmop6Gkbq9gN"
VAULT_ID = os.environ.get("ANTHROPIC_VAULT_ID") or "vlt_011CiSaweNmxvFTV9BJPNm3d"
RELAY = os.environ.get("ANTHROPIC_MANAGED_RELAY") or "https://rafiei-telegram-api-relay.vercel.app/api/managed"
PUBLIC = (os.environ.get("EDITOR_TELEGRAM_STUDIO_URL") or "https://editor.rafiei.co").rstrip("/") + "/api"
CONSOLE = "https://platform.claude.com/workspaces/default/agents/sessions/"
RUNTIME_USD_HOUR = 0.08
WEB_SEARCH_USD = 0.01
UPLOADS = "/mnt/session/uploads/"
MAX_OUTPUT = 1024 ** 3
PERSIAN = re.compile(r"[\u0600-\u06FF]")
IMAGES = {".png", ".jpg", ".jpeg", ".webp"}
ELEVEN = re.compile(r"^creative_")                     # what the studio's agent may do in ElevenLabs without asking: make and read media, nothing about the account
# The only ElevenLabs tools the model is given. The server offers about two hundred; their descriptions alone are 276,000 tokens, which made a plain «سلام»
# cost $1.45 (2026-12-27). The agent in the Console keeps its own settings: this narrows them per session.
ELEVEN_TOOLS = ("creative_list_voices", "creative_generate_speech", "creative_transcribe_audio", "creative_generate_image", "creative_edit_image",
                "creative_generate_video", "creative_generate_in_flow", "creative_create_flow", "creative_attach_reference_file", "creative_get_flow",
                "creative_get_flow_run_status", "creative_get_model_schema")
FALLBACK_USD = {"video": 0.45, "image": 0.08, "speech": 0.05, "flow": 0.10}     # an answer that names no price

MEDIA_HOSTS = {"elevenlabsusercontent.com", "storage.googleapis.com"}               # where ElevenLabs keeps what it made (previews are fetched from nowhere else)
MAX_PREVIEW = 80 * 1024 * 1024
KINDS = {"audio": ".mp3", "image": ".png", "video": ".mp4"}


class ApiError(RuntimeError):
    def __init__(self, status: int, kind: str, message: str):
        super().__init__(message or kind or f"HTTP {status}")
        self.status, self.kind = status, kind


ELEVEN_CREDIT_USD = 0.0001818                                             # 128.9871 credits = 2.34522 cents in a real answer (2026-12-27)


def lean_tools(tools: list[dict]) -> list[dict]:
    """The agent's own tools, with every MCP toolset cut down to ELEVEN_TOOLS (its permission policy is kept)."""
    out = []
    for tool in tools or []:
        if tool.get("type") == "mcp_toolset":
            policy = (tool.get("default_config") or {}).get("permission_policy")
            extra = {"permission_policy": policy} if policy else {}
            tool = {"type": "mcp_toolset", "mcp_server_name": tool["mcp_server_name"], "default_config": {"enabled": False, **extra},
                    "configs": [{"name": name, "enabled": True, **extra} for name in ELEVEN_TOOLS]}
        out.append(tool)
    return out


def configured() -> bool:
    from brain import lm_direct
    return bool(lm_direct.key_for("anthropic") and AGENT_ID and ENVIRONMENT_ID)


def _headers() -> dict:
    from brain import lm_direct
    return {**lm_direct.anthropic_relay_headers(lm_direct.key_for("anthropic")), "anthropic-version": "2023-06-01",
            "anthropic-beta": "managed-agents-2026-04-01"}


class Api:
    def __init__(self, client: httpx.AsyncClient | None = None):
        self.client = client or httpx.AsyncClient(base_url=RELAY, headers=_headers(), timeout=httpx.Timeout(60, connect=20))

    async def close(self) -> None:
        await self.client.aclose()

    async def call(self, method: str, path: str, *, retry: bool = True, timeout: float = 60, **kw) -> dict:
        """One JSON call. Reads are repeated on a network fault, 429 or 5xx; a write only when the service says it was not taken (429/529),
        so a message or a session is never made twice."""
        for attempt in range(5):
            try:
                r = await self.client.request(method, path, timeout=timeout, **kw)
            except httpx.TransportError as exc:
                if method != "GET" or not retry or attempt == 4:
                    raise ApiError(0, "network", f"connection to Claude failed ({type(exc).__name__})") from exc
                await asyncio.sleep(2 ** attempt); continue
            if r.status_code < 400:
                return r.json() if r.content else {}
            try: error = r.json().get("error") or {}
            except ValueError: error = {}
            again = r.status_code in {429, 529} or (method == "GET" and r.status_code >= 500)
            if not (retry and again) or attempt == 4:
                raise ApiError(r.status_code, str(error.get("type") or ""), str(error.get("message") or "")[:400])
            wait = r.headers.get("retry-after", "")
            await asyncio.sleep(min(60.0, float(wait)) if wait.replace(".", "", 1).isdigit() else 2 ** attempt)
        raise ApiError(0, "network", "unreachable")

    async def pages(self, path: str, **params) -> list[dict]:
        out, page = [], None
        while True:
            data = await self.call("GET", path, params={**params, **({"page": page} if page else {})})
            out += data.get("data") or []
            page = data.get("next_page")
            if not page:
                return out

    async def stream(self, session: str):
        """The session's live events. Ends when the relay's time limit closes it (the caller reconnects)."""
        async with self.client.stream("GET", f"/v1/sessions/{session}/events/stream", timeout=httpx.Timeout(60, connect=20, read=90),
                                      params=[("event_deltas[]", "agent.message"), ("event_deltas[]", "agent.thinking")]) as r:
            if r.status_code != 200:
                await r.aread()
                raise ApiError(r.status_code, "stream", "the event stream did not open")
            yield None                                         # open: the caller lists the history now, so nothing falls between the two
            data: list[str] = []
            async for line in r.aiter_lines():
                if line.startswith("data:"):
                    data.append(line[5:].strip())
                elif not line and data:
                    raw, data = "\n".join(data), []
                    try: value = json.loads(raw)
                    except ValueError: continue
                    if isinstance(value, dict) and value.get("type"):
                        yield value


# ── a big attachment is fetched by the relay with a signed, short-lived link ──

def file_ticket(user: str, cid: str, attachment: str) -> str:
    return pro.token("file:" + attachment, user, cid, hours=0.5)


def read_ticket(value: str) -> dict:
    claims = pro.verify(value)
    if not str(claims.get("run", "")).startswith("file:"):
        raise ValueError("not a file ticket")
    return {"attachment": claims["run"][5:], "user": claims["user"], "cid": claims["cid"]}


# ── words for the timeline ───────────────────────────────────────────────────

TOOLS_FA = {"bash": "اجرای دستور", "read": "دیدن فایل", "write": "نوشتن فایل", "edit": "اصلاح فایل", "glob": "پیدا کردن فایل‌ها", "grep": "جستجو در فایل‌ها",
            "web_search": "جستجو در وب", "web_fetch": "خواندن صفحهٔ وب",
            "creative_list_voices": "انتخاب صدای گوینده", "creative_generate_speech": "ساخت گویندگی", "creative_transcribe_audio": "تبدیل صدا به متن",
            "creative_generate_image": "ساخت تصویر", "creative_edit_image": "ویرایش تصویر", "creative_generate_video": "ساخت کلیپ ویدیویی",
            "creative_generate_in_flow": "ساخت موسیقی یا افکت صوتی", "creative_get_flow_run_status": "بررسی آماده‌شدن خروجی"}


def label(name: str, args: dict) -> str:
    said = str(args.get("description") or "").strip()
    if said and PERSIAN.search(said):
        return said[:200]
    if name == "read" and Path(str(args.get("file_path") or args.get("path") or "")).suffix.lower() in IMAGES:
        return "بررسی تصویر"
    if name == "bash":
        command = str(args.get("command") or "")
        for pattern, text in ((r"remotion\b.*\brender|\brender(-frames)?\.(m?js|py|ts)", "رندر ویدیو"), (r"\bffprobe\b", "بررسی فایل خروجی"), (r"\bffmpeg\b", "کار روی ویدیو و صدا"),
                              (r"\b(npm|pip3?|apt(-get)?) (i|install|add)\b", "نصب ابزار لازم"), (r"\b(curl|wget)\b", "دریافت فایل")):
            if re.search(pattern, command): return text
    return TOOLS_FA.get(name) or ("کار با ابزار الون‌لبز" if ELEVEN.match(name) else "انجام یک قدم")


ERRORS_FA = {"billing_error": "اعتبار حساب Anthropic تمام شده است؛ مدیر باید آن را شارژ کند.", "model_overloaded_error": "سرویس Claude الان شلوغ است.",
             "model_rate_limited_error": "سقف درخواست‌های حساب Claude پر شده است.", "model_request_failed_error": "درخواست به مدل Claude ناموفق بود.",
             "mcp_connection_failed_error": "اتصال به الون‌لبز برقرار نشد.", "mcp_authentication_failed_error": "ورود به حساب الون‌لبز پذیرفته نشد؛ مدیر باید اتصال را تازه کند.",
             "credential_host_unreachable_error": "اتصال به الون‌لبز برقرار نشد."}


def _detail(name: str, args: dict) -> str:
    """What the step does, shown when the person opens its row."""
    path = str(args.get("file_path") or args.get("path") or "")
    if name == "bash": return "$ " + str(args.get("command") or "")
    if name == "write": return f"{path}\n{args.get('content') or ''}"
    if name == "edit": return f"{path}\n- {str(args.get('old_string') or '')[:400]}\n+ {str(args.get('new_string') or '')[:900]}"
    if name == "read" and path: return path
    return str(args.get("prompt") or args.get("text") or "") or json.dumps(args, ensure_ascii=False)


def _json(content) -> dict:
    """The JSON object an MCP tool answered with ({} when there is none)."""
    for block in content if isinstance(content, list) else [{"type": "text", "text": content}]:
        try: value = json.loads(block.get("text") or "")
        except (ValueError, TypeError, AttributeError): continue
        if isinstance(value, dict): return value
    return {}


def _media(content) -> list[dict]:
    """Finished media in an ElevenLabs answer: [{id, kind, urls}], the direct address first."""
    data, found = _json(content), {}
    for key, fields in (("media", ("url",)), ("generation_links", ("download_url", "fallback_download_url")), ("generations", ("content_url", "full_res_url"))):
        for item in data.get(key) or []:
            if not isinstance(item, dict): continue
            id_, kind = str(item.get("generation_id") or item.get("id") or ""), str(item.get("kind") or item.get("modality") or "")
            if not id_ or kind not in KINDS: continue
            urls = found.setdefault(id_, {"id": id_, "kind": kind, "urls": []})["urls"]
            urls += [item[f] for f in fields if isinstance(item.get(f), str) and item[f] not in urls]
    return [m for m in found.values() if m["urls"]]


def _texts(content) -> str:
    if isinstance(content, str): return content
    return "\n".join(str(b.get("text") or "") for b in content or [] if isinstance(b, dict) and b.get("type") == "text")


def _hide(text: str) -> str:
    """Signed links and codes never reach the timeline."""
    return re.sub(r"(https?://[^\s\"'?]+)\?[^\s\"']+", r"\1", text)


def generation_usd(name: str, args: dict, content, failed: bool) -> float:
    """What one ElevenLabs call cost: the price its answer names, else a flat price for its kind. Reading, estimates and failures cost nothing."""
    if failed or args.get("estimate_only") or not re.match(r"creative_(generate|edit|run|transcribe|design)", name):
        return 0.0
    text = _texts(content)
    if re.search(r"nothing was (generated|charged)|needs_confirmation\"?\s*:\s*true", text, re.I):
        return 0.0
    try: data = json.loads(text)
    except ValueError: data = None
    found: list[float] = []

    def visit(node, depth=0):
        if depth > 6: return
        if isinstance(node, dict):
            for key in ("charged_price_cents", "price_cents", "cost_cents"):
                if isinstance(node.get(key), (int, float)):
                    found.append(float(node[key])); return
            for value in node.values(): visit(value, depth + 1)
        elif isinstance(node, list):
            for value in node: visit(value, depth + 1)
    visit(data)
    if found:
        return round(max(found) / 100, 5)
    kind = "video" if "video" in name else "image" if "image" in name else "speech" if "speech" in name or "voice" in name or "transcribe" in name else "flow"
    return FALLBACK_USD[kind]


def _bill_usd(claims: dict, route: str, model: str, usd: float) -> int:
    """A charge that has a price instead of tokens, on the same ledger as every other call."""
    from brain import lm_gateway as gw
    values = ((gw.user_context, str(claims["user"])), (gw.conversation_context, claims["cid"]), (gw.job_context, claims["run"]), (gw.work_context, ("pro", claims["run"])))
    tokens = [(var, var.set(value)) for var, value in values]
    try:
        record = gw._record(route, "messages", model, time.monotonic(), [], response={"model": model})
        record.update(status="success", transport="managed-agents", provider=route, cost=round(usd, 6), input_tokens=None, output_tokens=None)
        gw._audit(record)
        return int(record.get("credits") or 0)
    finally:
        for var, token in tokens: var.reset(token)


# ── one run ──────────────────────────────────────────────────────────────────

class Run:
    media = None                                                           # tests put a fake transport here

    def __init__(self, record: dict, api: Api | None = None):
        self.record, self.api = record, api or Api()
        self.rid, self.cid, self.user = record["id"], record["conversation_id"], record["user_key"]
        self.claims = {"run": self.rid, "cid": self.cid, "user": self.user}
        self.request = record["data"].get("request") or {}
        self.state: dict = dict(record["data"].get("managed") or {})        # session_id, cursor, sent, files, uploads, eleven_usd, active_seconds
        self.model = pro.MODEL
        self.seen: set[str] = set()
        self.calls: dict[str, dict] = {}                                    # open tool calls: id -> {name, args, label}
        self.live: dict[str, dict] = {}                                     # reply being written: event id -> {text, open, at}
        self.answered: set[str] = set()
        self.error = ""
        self.stopping = 0.0
        self.waiting = 0                                                    # messages sent mid-run that the agent has not taken yet
        self.idle_at = 0.0
        self.files_at = 0.0
        self.interrupted = 0.0                                              # when the session took the Stop
        self.sending = False                                                # a message of the person is on its way to the session
        self.thinking: set[str] = set()                                     # open «thinking» rows
        self.note = ""                                                      # the agent's last text that was not shown as a message
        self.spoke = False
        words = str(self.request.get("text") or "")
        self.persian = bool(PERSIAN.search(words)) or not words.strip()     # a person who writes in another language sees that language

    async def save(self, **values) -> None:
        self.state.update(values)
        await store.update(self.rid, self.user, patch={"managed": dict(self.state)})

    async def emit(self, kind: str, **data) -> None:
        await repo.emit(self.cid, kind, {**data, "agent_mode": "pro", "run_id": self.rid})

    async def row(self, kind: str, tool: str, id_: str, text: str, **data) -> None:
        await self.emit(kind, tool="pro_" + tool[:40], activity_id=id_[:80], stage="pro", message=text[:200], **data)

    # files the person attached
    async def upload(self, ids: list) -> list[dict]:
        """The person's files in the session. A file already given to this session is not sent again."""
        known = dict(self.state.get("uploads") or {})
        fresh = [str(i) for i in ids if str(i) not in known]
        for row in (await repo.get_attachments(fresh, self.cid, self.user) if fresh else []):
            name = re.sub(r"[^\w.\- ]", "_", Path(row["filename"]).name)[-120:] or "file"
            if any(v["name"] == name for v in known.values()):
                name = f"{row['id'][:6]}-{name}"
            path = Path(row["path"])
            await self.row("tool.started", "upload", "up-" + row["id"], f"فرستادن «{row['filename'][:80]}» برای ایجنت")
            if path.stat().st_size <= 3_500_000:
                body = await asyncio.to_thread(path.read_bytes)
                done = await self.api.call("POST", "/v1/files", files={"file": (name, body, row["mime_type"] or "application/octet-stream")}, timeout=120)
            else:
                link = f"{PUBLIC}/internal/pro/file/{file_ticket(self.user, self.cid, row['id'])}"
                done = await self.api.call("POST", "/v1/files/from-url", json={"url": link, "filename": name, "mime_type": row["mime_type"]}, timeout=295)
            await self.row("tool.completed", "upload", "up-" + row["id"], f"فرستادن «{row['filename'][:80]}» برای ایجنت")
            known[row["id"]] = {"file_id": done["id"], "name": name, "mounted": False}
            await self.save(uploads=known)
        return [known[str(i)] for i in ids if str(i) in known]

    async def mount(self) -> None:
        """Files uploaded for a session that already exists are added to it."""
        uploads = dict(self.state.get("uploads") or {})
        for key, item in uploads.items():
            if not item.get("mounted"):
                await self.api.call("POST", f"/v1/sessions/{self.state['session_id']}/resources",
                                    json={"type": "file", "file_id": item["file_id"], "mount_path": UPLOADS + item["name"]})
                uploads[key] = {**item, "mounted": True}
                await self.save(uploads=uploads)

    @staticmethod
    def message(text: str, files: list[dict]) -> dict:
        """The person's own words, unchanged. Nothing is added, except where their attached files are (the agent cannot find them otherwise)."""
        blocks = [{"type": "text", "text": text.strip()}] if text.strip() else []
        if files:
            blocks.append({"type": "text", "text": "Attached files: " + ", ".join(UPLOADS + f["name"] for f in files)})
        return {"type": "user.message", "content": blocks}

    async def send(self, body: dict) -> None:
        """One message to the session, never twice: when the answer is lost, the session's history says whether it arrived."""
        path = f"/v1/sessions/{self.state['session_id']}/events"
        try:
            await self.api.call("POST", path, json={"events": [body]})
        except ApiError as exc:
            if 0 < exc.status < 500: raise
            await asyncio.sleep(3)
            if not await self.arrived(body): raise

    async def arrived(self, body: dict) -> bool:
        events = await self.api.pages(f"/v1/sessions/{self.state['session_id']}/events", limit=1000)
        cursor = self.state.get("cursor")
        at = next((i for i, e in enumerate(events) if e.get("id") == cursor), -1) if cursor else -1
        return any(e["type"] == "user.message" and _texts(e.get("content")) == _texts(body["content"]) and e["id"] not in self.seen for e in events[at + 1:])

    async def stopped(self) -> bool:
        """The person pressed Stop (the run is cancelled, or the chat's stop counter moved)."""
        from app.studio_flags import generation
        record = await store.get_run(self.rid, self.user)
        now_generation = await asyncio.to_thread(generation, self.user, self.cid)
        return record["status"] in {"cancelled", "stopped", "failed"} or now_generation != record["data"].get("stop_generation", now_generation)

    async def open_session(self) -> None:
        """The chat's session: the one its earlier runs used, or a new one."""
        if not self.state.get("session_id"):
            earlier = [r for r in await store.runs(self.cid, self.user) if r["id"] != self.rid and (r["data"].get("managed") or {}).get("session_id") and r["data"]["managed"].get("lean")]
            for other in reversed(earlier):
                old = other["data"]["managed"]
                try:
                    session = await self.api.call("GET", f"/v1/sessions/{old['session_id']}")
                except ApiError as exc:
                    if exc.status == 404: continue
                    raise
                if session.get("status") == "terminated" or session.get("archived_at"):
                    continue
                history = await self.api.pages(f"/v1/sessions/{old['session_id']}/events", limit=1000)
                await self.save(session_id=old["session_id"], lean=True, uploads=old.get("uploads") or {}, files=old.get("files") or [],
                                active_seconds=float(old.get("active_seconds") or 0), searches=int(old.get("searches") or 0), cursor=old.get("cursor"))
                self.model = str((((session.get("agent") or {}).get("model") or {}).get("id")) or self.model)
                at = next((i for i, e in enumerate(history) if e.get("id") == old.get("cursor")), None)
                for event in history[at + 1:] if at is not None else []:       # model calls that ended after the earlier run was closed: used, so charged
                    if event["type"] == "span.model_request_end": await self.handle(event)
                self.seen.update(e["id"] for e in history)
                await self.save(cursor=history[-1]["id"] if history else None)
                break
        files = await self.upload(self.request.get("attachment_ids") or [])
        if not self.state.get("session_id"):
            uploads = {k: {**v, "mounted": True} for k, v in (self.state.get("uploads") or {}).items()}
            agent = await self.api.call("GET", f"/v1/agents/{AGENT_ID}")
            session = await self.api.call("POST", "/v1/sessions", timeout=120, json={
                "agent": {"type": "agent_with_overrides", "id": AGENT_ID, "version": agent["version"], "tools": lean_tools(agent.get("tools"))}, "environment_id": ENVIRONMENT_ID, **({"vault_ids": [VAULT_ID]} if VAULT_ID else {}),
                "title": "EditorGPT chat " + self.cid[:8], "metadata": {"conversation": self.cid},
                **({"resources": [{"type": "file", "file_id": v["file_id"], "mount_path": UPLOADS + v["name"]} for v in uploads.values()]} if uploads else {})})
            await self.save(session_id=session["id"], uploads=uploads, cursor=None, files=[], lean=True)
        else:
            session = await self.api.call("GET", f"/v1/sessions/{self.state['session_id']}")
            await self.mount()
        self.model = str((((session.get("agent") or {}).get("model") or {}).get("id")) or self.model)
        if not self.state.get("sent"):
            body = self.message(self.request.get("text") or "", files)
            if self.state.get("sending") and await self.arrived(body):      # a restart fell between sending and saving: look before sending again
                await self.save(sent=True); return
            if await self.stopped():                                        # stopped while the files were on their way: nothing is sent, nothing is spent
                self.stopping = self.interrupted = time.monotonic(); return
            await self.save(sending=True)
            await self.send(body)
            await self.save(sent=True)

    async def _history(self) -> list[dict]:
        """The session's events after the saved cursor."""
        events = await self.api.pages(f"/v1/sessions/{self.state['session_id']}/events", limit=1000)
        cursor = self.state.get("cursor")
        index = next((i for i, e in enumerate(events) if e.get("id") == cursor), -1) if cursor else -1
        self.seen.update(e["id"] for e in events[:index + 1])
        # After a restart the open calls are known again (their results must be named and charged), and a question already answered is not answered twice.
        answers = {str(e.get("tool_use_id") or e.get("mcp_tool_use_id") or e.get("custom_tool_use_id") or "") for e in events}
        self.answered |= answers - {""}
        closed = {str(e.get("tool_use_id") or e.get("mcp_tool_use_id") or "") for e in events[:index + 1] if e["type"].endswith("tool_result")}
        for e in events[:index + 1]:
            if e["type"] in {"agent.tool_use", "agent.mcp_tool_use", "agent.custom_tool_use"} and e["id"] not in closed:
                self.calls.setdefault(e["id"], self.opened(e))
        return events[index + 1:]

    @staticmethod
    def opened(event: dict) -> dict:
        args = event.get("input") if isinstance(event.get("input"), dict) else {}
        name = str(event.get("name") or "")
        return {"name": name, "args": args, "kind": event["type"], "label": label(name, args)}

    # what the agent writes
    async def text(self, id_: str, text: str, final: bool) -> None:
        from app import studio_live
        item = self.live.setdefault(id_, {"open": False, "at": 0.0})
        response = "pro-" + id_[-24:]
        text = text[:20000]
        if not item["open"] and (not self.persian or PERSIAN.search(text)) and (final or len(text.strip()) >= 8):
            item["open"] = True
            await self.emit("assistant.response.started", response_id=response)
        if not final:
            if item["open"] and time.monotonic() - item["at"] > 0.35:
                item["at"] = time.monotonic()
                studio_live.publish(self.cid, "assistant.response.delta", {"response_id": response, "text": text})
            return
        self.live.pop(id_, None)
        if item["open"]:
            self.spoke = True
            saved = await repo.add_message(self.cid, self.user, "assistant", text.strip(), agent_mode="pro")
            await self.emit("assistant.response.completed", response_id=response, text=text.strip(), message_id=saved["id"])
        elif text.strip():                                       # a note with no Persian in it is a closed row in the timeline, not a message
            self.note = text.strip()
            await self.row("tool.completed", "think", id_, "یادداشت ایجنت", response=text.strip()[:1500])

    async def bill(self, credits: int, usage: dict | None = None) -> None:
        from app.routers import agent_proxy
        await agent_proxy._add_spent(self.claims, credits, usage or {})

    async def picture(self, content) -> str | None:
        """The picture the agent looked at, as a thumbnail on its row."""
        for block in content if isinstance(content, list) else []:
            source = (block.get("source") or {}) if isinstance(block, dict) and block.get("type") == "image" else {}
            suffix = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}.get(source.get("media_type"))
            if suffix and source.get("type") == "base64" and len(source.get("data") or "") < 20_000_000:
                folder = self._folder()
                path = folder / f".managed-{uuid.uuid4().hex}{suffix}"
                await asyncio.to_thread(path.write_bytes, base64.b64decode(source["data"]))
                return (await self._register(path, "view" + suffix))["id"]
        return None

    async def handle(self, event: dict) -> None:
        kind = event["type"]
        if kind == "event_start":
            target = event.get("event") or {}
            if target.get("type") == "agent.thinking" and target.get("id") not in self.seen:
                self.thinking.add(target["id"])
                await self.row("tool.started", "think", target["id"], "در حال فکر کردن…")
            return
        if kind == "event_delta":
            id_, part = str(event.get("event_id") or ""), event.get("delta") or {}
            if id_ and id_ not in self.seen:
                item = self.live.setdefault(id_, {"open": False, "at": 0.0})
                item["text"] = item.get("text", "") + str((part.get("content") or {}).get("text") or "")
                await self.text(id_, item["text"], False)
            return
        id_ = event.get("id")
        if not id_ or (id_ in self.seen and kind != "user.message"):
            return
        if kind == "user.message":                              # first seen while queued (no time), again when the agent takes it
            if event.get("processed_at") and id_ not in self.seen:
                self.seen.add(id_); self.waiting = max(0, self.waiting - 1)
            return
        self.seen.add(id_)
        if kind in {"span.model_request_end", "agent.mcp_tool_result", "agent.message", "agent.tool_result"}:
            await self.save(cursor=id_)                         # saved before the charge: after a crash a call is skipped, never charged twice
        if kind not in {"session.status_idle", "session.usage", "session.thread_status_idle"}:
            self.idle_at = 0.0
        if kind == "agent.message":
            await self.text(id_, _texts(event.get("content")), True)
        elif kind == "agent.thinking":
            self.thinking.discard(id_)
            await self.row("tool.completed", "think", id_, "فکر کردن دربارهٔ قدم بعدی")
        elif kind in {"agent.tool_use", "agent.mcp_tool_use", "agent.custom_tool_use"}:
            call = self.calls[id_] = self.opened(event)
            await self.row("tool.started", call["name"] or "work", id_, call["label"], request=_hide(_detail(call["name"], call["args"]))[:1500])
        elif kind in {"agent.tool_result", "agent.mcp_tool_result"}:
            await self.result(event)
        elif kind == "span.model_request_end":
            usage = event.get("model_usage") or {}
            if not event.get("is_error"): self.error = ""       # an earlier fault passed: the model answered again
            if int(usage.get("cache_creation_input_tokens") or 0) > 100_000:
                log.error("managed run %s: one call wrote %s tokens to the cache (are too many tools attached?)", self.rid, usage["cache_creation_input_tokens"])
            if sum(int(usage.get(k) or 0) for k in ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")):
                from app.routers import agent_proxy
                credits = await asyncio.to_thread(agent_proxy._audit, self.claims, self.model, usage, time.monotonic())
                await self.bill(credits, usage)
        elif kind == "session.usage":
            await self.runtime(event.get("usage") or {})
        elif kind == "session.error":
            await self.fault(event)
        elif kind == "agent.thread_context_compacted":
            await self.row("tool.completed", "think", id_, "خلاصه‌کردن گفتگو برای ادامهٔ کار")
        elif kind == "session.status_idle":
            await self.idle(event)
        elif kind == "session.status_terminated":
            self.state["ended"] = "terminated"

    async def result(self, event: dict) -> None:
        call_id = str(event.get("tool_use_id") or event.get("mcp_tool_use_id") or "")
        call = self.calls.pop(call_id, None) or {"name": "", "args": {}, "label": "انجام یک قدم"}
        failed, content = bool(event.get("is_error")), event.get("content")
        data: dict = {"response": _hide(_texts(content))[:1500]}
        mcp = event["type"] == "agent.mcp_tool_result"
        try:
            shown = await self.picture(content)
            if shown: data["image"] = shown
            if mcp and not failed:
                made = await self.previews(content)
                if made: data["previews"] = made
        except Exception:
            log.warning("managed run %s: preview failed", self.rid, exc_info=True)
        await self.row("tool.failed" if failed else "tool.completed", call["name"] or "work", call_id, call["label"], **data)
        if mcp: await self.eleven(call["name"], call["args"], content, failed)
        if time.monotonic() - self.files_at > 20:
            self.files_at = time.monotonic()
            await self.outputs(pictures_only=True)

    async def fault(self, event: dict) -> None:
        """A session error: one the service repeats by itself is a note in the timeline; only an error that ended the turn fails the run."""
        error = event.get("error") or {}
        kind, retry = str(error.get("type") or ""), str((error.get("retry_status") or {}).get("type") or "")
        said = ERRORS_FA.get(kind) or "سرویس Claude خطا داد."
        log.warning("managed run %s: %s (%s) %s", self.rid, kind, retry, str(error.get("message") or "")[:300])
        if retry == "retrying":
            await self.row("tool.completed", "retry", "retry-" + kind, said + " دوباره تلاش می‌شود.")
        elif kind.startswith(("mcp_", "credential_")):           # the agent goes on without that tool
            await self.row("tool.failed", "elevenlabs", event["id"], said)
        else:
            self.error = said

    async def previews(self, content) -> list[dict]:
        """Voices, pictures and clips ElevenLabs finished, playable on their row."""
        out, shown = [], list(self.state.get("shown") or [])
        for item in _media(content)[:8]:
            if item["id"] in shown: continue
            for url in item["urls"]:
                parsed = httpx.URL(url)
                if parsed.scheme != "https" or parsed.host not in MEDIA_HOSTS: continue
                suffix = Path(parsed.path).suffix.lower()
                from app.routers.agent_proxy import KIND_BY_SUFFIX
                if KIND_BY_SUFFIX.get(suffix) != item["kind"]: suffix = KINDS[item["kind"]]
                path = self._folder() / f".managed-{uuid.uuid4().hex}{suffix}"
                try:
                    async with asyncio.timeout(60):
                        await self.fetch(url, path)
                except Exception as exc:
                    path.unlink(missing_ok=True)
                    log.warning("managed run %s: preview not fetched from %s (%s)", self.rid, parsed.host, type(exc).__name__); continue
                row = await self._register(path, {"audio": "audio", "image": "image", "video": "clip"}[item["kind"]] + suffix)
                out.append({"id": row["id"], "kind": item["kind"]}); shown.append(item["id"]); break
        if out: await self.save(shown=shown[-200:])
        return out

    async def fetch(self, url: str, path: Path) -> None:
        # Through the relay: ElevenLabs' storage refuses this server's country (HTTP 403).
        async with httpx.AsyncClient(timeout=60, headers=_headers(), transport=self.media) as client, client.stream("POST", RELAY + "/v1/media/from-url", json={"url": url}) as r:
            r.raise_for_status()
            size = 0
            with path.open("wb") as out:
                async for chunk in r.aiter_bytes(1 << 20):
                    size += len(chunk)
                    if size > MAX_PREVIEW: raise ValueError("preview too big")
                    await asyncio.to_thread(out.write, chunk)
            if not size: raise ValueError("empty preview")

    async def eleven(self, name: str, args: dict, content, failed: bool) -> None:
        """ElevenLabs' charges. A generation answers at once with its sessions and is priced when it is finished (its status names the exact price);
        what the agent never asked about again is charged at a flat price when the run ends."""
        waiting, done = dict(self.state.get("eleven_open") or {}), list(self.state.get("eleven_done") or [])
        data = _json(content)
        usd = generation_usd(name, args, content, failed)
        if usd > 0:
            sessions = [str(x) for x in (data.get("session_ids") or [data.get("session_id")]) if x]
            named = [c for r in data.get("results") or [] if isinstance(r, dict) and isinstance(r.get("credit_costs"), dict) for c in r["credit_costs"].values()]
            if named and all(isinstance(c, (int, float)) for c in named): usd = sum(named) * ELEVEN_CREDIT_USD      # its own credits, also when it is free (a transcript)
            for one in sessions: waiting[one] = round(usd / len(sessions), 5)
            if not sessions: await self.eleven_bill(name, usd)
        asked = {str(x) for x in args.get("session_ids") or []} | {str(x) for x in data.get("session_ids") or []}
        mine = asked & set(waiting)
        if mine:
            states = [g for g in data.get("generations") or [] if isinstance(g, dict)]
            for g in states:
                cents = (g.get("price") or {}).get("price_cents") if isinstance(g.get("price"), dict) else None
                if g.get("status") == "completed" and g.get("id") not in done:
                    done.append(g.get("id"))
                    await self.save(eleven_done=done[-300:])
                    await self.eleven_bill(str(g.get("modality") or name), float(cents) / 100 if isinstance(cents, (int, float)) else waiting[sorted(mine)[0]])
            if data.get("all_completed") or (data.get("has_failures") and not any(g.get("status") not in {"completed", "failed"} for g in states)):
                for one in mine: waiting.pop(one, None)
        if waiting != (self.state.get("eleven_open") or {}): await self.save(eleven_open=waiting)

    async def eleven_bill(self, what: str, usd: float) -> None:
        if usd <= 0: return
        credits = await asyncio.to_thread(_bill_usd, self.claims, "elevenlabs_mcp", "elevenlabs/" + what[:60], usd)
        await self.save(eleven_usd=round(float(self.state.get("eleven_usd") or 0) + usd, 5), eleven_credits=int(self.state.get("eleven_credits") or 0) + credits,
                        eleven_calls=int(self.state.get("eleven_calls") or 0) + 1)
        await self.bill(credits)

    async def settle(self) -> None:
        """What is still unpaid when the run ends: generations never asked about again, and the last seconds of the sandbox."""
        waiting = dict(self.state.get("eleven_open") or {})
        if waiting:
            await self.save(eleven_open={})
            for usd in waiting.values(): await self.eleven_bill("unconfirmed", float(usd))
        if self.state.get("session_id") and self.state.get("sent"):
            session = await self.api.call("GET", f"/v1/sessions/{self.state['session_id']}")
            await self.runtime(session.get("usage") or {})

    async def runtime(self, usage: dict) -> None:
        """The sandbox's running time and web searches, charged by what was added since the last charge."""
        active, searches = float(usage.get("active_seconds") or 0), int((usage.get("server_tool_use") or {}).get("web_search_requests") or 0)
        usd = max(0.0, active - float(self.state.get("active_seconds") or 0)) / 3600 * RUNTIME_USD_HOUR + max(0, searches - int(self.state.get("searches") or 0)) * WEB_SEARCH_USD
        await self.save(active_seconds=max(active, float(self.state.get("active_seconds") or 0)), searches=max(searches, int(self.state.get("searches") or 0)))
        if usd > 0:
            await self.bill(await asyncio.to_thread(_bill_usd, self.claims, "pro_agent", "claude-managed-runtime", usd))

    async def idle(self, event: dict) -> None:
        reason = event.get("stop_reason") or {}
        if reason.get("type") == "requires_action":
            await self.confirm([str(i) for i in reason.get("event_ids") or []])
            return
        if reason.get("type") == "retries_exhausted" and not self.error:
            self.error = "سرویس Claude پاسخ نداد."
        if reason.get("type") == "budget_reached": self.error = "سقف هزینهٔ این نشست پر شده است."
        if "refusal" in {reason.get("type"), (event.get("stop_details") or {}).get("type"), (reason.get("stop_details") or {}).get("type")}:
            self.error = "ایجنت این درخواست را انجام نمی‌دهد."
        self.state["stop_reason"] = reason.get("type")
        self.idle_at = time.monotonic()

    async def confirm(self, ids: list[str]) -> None:
        """Calls the session paused on. Media generation in ElevenLabs is what the agent is for (and is charged to the person); anything else is refused."""
        answers = []
        for id_ in ids or list(self.calls):
            call = self.calls.get(id_)
            if not call or id_ in self.answered:
                continue
            self.answered.add(id_)
            if call["kind"] == "agent.custom_tool_use":
                answers.append({"type": "user.custom_tool_result", "custom_tool_use_id": id_, "is_error": True,
                                "content": [{"type": "text", "text": "This tool is not available in the studio."}]})
            elif call["kind"] == "agent.tool_use" or ELEVEN.match(call["name"]):
                answers.append({"type": "user.tool_confirmation", "tool_use_id": id_, "result": "allow"})
            else:
                answers.append({"type": "user.tool_confirmation", "tool_use_id": id_, "result": "deny", "deny_message": "Not allowed in the studio. Continue without it."})
        if answers:
            await self.api.call("POST", f"/v1/sessions/{self.state['session_id']}/events", json={"events": answers})

    # what the agent made
    def _folder(self) -> Path:
        from app.studio_ingest import attachment_folder
        return attachment_folder(self.user, self.cid)

    async def _register(self, path: Path, filename: str) -> dict:
        """A finished file on disk becomes an attachment of the chat (not an upload: no quota)."""
        from app.routers.agent_proxy import KIND_BY_SUFFIX, MIME
        suffix = path.suffix.lower()
        row = await repo.create_attachment(self.cid, self.user, kind=KIND_BY_SUFFIX[suffix], filename=filename[:255], path=str(path), mime_type=MIME[suffix],
                                           size_bytes=path.stat().st_size, metadata={"source": "pro", "run_id": self.rid})
        return row

    async def outputs(self, pictures_only: bool = False) -> int:
        """New files of /mnt/session/outputs/: pictures while the agent works, everything when it is done."""
        from app.routers.agent_proxy import KIND_BY_SUFFIX
        try:
            listed = await self.api.pages("/v1/files", scope_id=self.state["session_id"], limit=100)
        except ApiError:
            log.warning("managed run %s: outputs not listed", self.rid, exc_info=True)
            return 0
        done = list(self.state.get("files") or [])
        pictures, films, other, broken = [], [], [], []
        for item in reversed(listed):
            suffix = Path(str(item.get("filename") or "")).suffix.lower()
            if item["id"] in done or not item.get("downloadable") or (pictures_only and suffix not in IMAGES):
                continue
            name = Path(str(item["filename"]).replace("\\", "/")).name
            if suffix not in KIND_BY_SUFFIX or int(item.get("size_bytes") or 0) > MAX_OUTPUT:
                other.append(name); done.append(item["id"]); continue
            path = self._folder() / f"managed-{uuid.uuid4().hex}{suffix}"
            try:
                await self.download(item, path)
                row = await self._register(path, name)
            except Exception:
                path.unlink(missing_ok=True)
                log.warning("managed run %s: output %s not received", self.rid, item["id"], exc_info=True)
                broken.append(name); continue
            done.append(item["id"])
            (pictures if suffix in IMAGES else films).append((row, name))
        await self.save(files=done)
        for i in range(0, len(pictures), 12):
            await repo.add_message(self.cid, self.user, "assistant", "پیش‌نمایش", [r["id"] for r, _ in pictures[i:i + 12]], agent_mode="pro")
        for row, name in films:
            await repo.add_message(self.cid, self.user, "assistant", "خروجی آماده است.", [row["id"]], agent_mode="pro")
            await self.emit("pro.output", attachment_id=row["id"], title=name[:200])
            made = {"attachment_id": row["id"], "title": name[:200]}
            await store.update(self.rid, self.user, patch=lambda data: {"pro": {**(data.get("pro") or {}), "outputs": [*((data.get("pro") or {}).get("outputs") or []), made]}})
        if other and not pictures_only:
            await self.row("tool.completed", "files", "files-" + self.rid, "فایل‌های پروژه نگه داشته شد", response="\n".join(other)[:1500])
        if broken and not pictures_only:
            self.error = "دریافت این خروجی کامل نشد: " + "، ".join(broken)[:200]
        return len(films) + len(pictures)

    async def download(self, item: dict, path: Path) -> None:
        for attempt in range(3):
            try:
                size = 0
                async with self.api.client.stream("GET", f"/v1/files/{item['id']}/content", timeout=httpx.Timeout(60, read=120)) as r:
                    if r.status_code != 200:
                        raise ApiError(r.status_code, "file", "the file was not given")
                    with path.open("wb") as out:
                        async for chunk in r.aiter_bytes(1 << 20):
                            size += len(chunk)
                            await asyncio.to_thread(out.write, chunk)
                if size != int(item.get("size_bytes") or size):
                    raise ApiError(0, "file", "the file arrived cut")
                return
            except (ApiError, httpx.TransportError):
                if attempt == 2: raise
                await asyncio.sleep(2 * (attempt + 1))

    # the person's side while it runs
    async def attend(self) -> None:
        """Every two seconds: the Stop button interrupts the session (repeated until the session took it), messages sent mid-run go to it."""
        while True:
            await asyncio.sleep(2)
            try:
                if not self.stopping and await self.stopped(): self.stopping = time.monotonic()
                if self.stopping:
                    if not self.interrupted:
                        await self.interrupt()
                        self.interrupted = time.monotonic()
                    continue
                self.sending = True
                taken: list = []
                def take(data: dict) -> dict:
                    state = dict(data.get("pro") or {}); taken[:] = state.get("inbox") or []
                    return {"pro": {**state, "inbox": []}} if taken else {}
                if ((await store.get_run(self.rid, self.user))["data"].get("pro") or {}).get("inbox"):
                    await store.update(self.rid, self.user, patch=take)
                for item in taken:
                    files = await self.upload(item.get("attachment_ids") or [])
                    await self.mount()
                    body = self.message(item.get("text") or "", files)
                    if not body["content"]: continue
                    try: await self.send(body)
                    except Exception:
                        log.warning("managed run %s: a mid-run message was not taken", self.rid, exc_info=True)
                        await self.row("tool.failed", "pro_inbox", "inbox-" + uuid.uuid4().hex[:8], "پیام شما به ایجنت نرسید؛ لطفاً دوباره بفرستید.")
                        continue
                    self.waiting += 1
                    self.idle_at = 0.0
            except asyncio.CancelledError:
                raise
            except Exception:
                log.warning("managed run %s: attend failed", self.rid, exc_info=True)
            finally:
                self.sending = False

    async def interrupt(self) -> None:
        await self.api.call("POST", f"/v1/sessions/{self.state['session_id']}/events", json={"events": [{"type": "user.interrupt"}]})

    def over(self) -> bool:
        now = time.monotonic()
        if self.state.get("ended"): return True
        if self.stopping:                                        # the session must have taken the Stop: an agent nobody watches would go on spending
            return bool(self.interrupted and (self.idle_at or now - self.interrupted > 45)) or now - self.stopping > 300
        if self.sending: return False
        return bool(self.idle_at) and (not self.waiting or now - self.idle_at > 60)

    async def follow(self) -> None:
        """Until the agent's turn is over: open the stream, read what was missed from the history, then live; again after every cut."""
        faults = 0
        while not self.over():
            queue: asyncio.Queue = asyncio.Queue()

            async def pump():
                try:
                    async for event in self.api.stream(self.state["session_id"]): await queue.put(("event", event))
                    await queue.put(("end", None))
                except asyncio.CancelledError: raise
                except Exception as exc: await queue.put(("fault", exc))
            task = asyncio.create_task(pump())
            try:
                while not self.over():
                    try: what, value = await asyncio.wait_for(queue.get(), 1.0)
                    except asyncio.TimeoutError: continue
                    if what == "end": break
                    if what == "fault":
                        if isinstance(value, ApiError) and value.status in {401, 403, 404}: raise value
                        faults += 1
                        if faults > 40: raise ApiError(0, "network", "ارتباط با سرویس Claude برقرار نشد.")
                        await asyncio.sleep(min(20, 2 * faults)); break
                    if value is None:
                        for event in await self._history(): await self.handle(event)
                        faults = 0
                        continue
                    await self.handle(value)
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    async def finish(self, status: str, error: str = "") -> None:
        for id_, call in list(self.calls.items()):
            await self.row("tool.failed", call["name"] or "work", id_, call["label"])
        for id_, item in list(self.live.items()):
            if item["open"]: await self.emit("assistant.response.failed", response_id="pro-" + id_[-24:])
        for id_ in self.thinking: await self.row("tool.completed", "think", id_, "فکر کردن دربارهٔ قدم بعدی")
        try: await self.settle()
        except Exception: log.warning("managed run %s: the last charges were not read", self.rid, exc_info=True)
        if status == "completed" and not self.spoke and self.note:            # the only answer was in another language: still an answer
            await repo.add_message(self.cid, self.user, "assistant", self.note, agent_mode="pro")
        self.state["closed"] = True
        left: list = []
        extra: dict = {}
        def close(data: dict) -> dict:
            state = dict(data.get("pro") or {})
            left[:] = state.pop("inbox", None) or []
            if status == "stopped" and left: extra["late"] = list(left)       # a run stopped for credit gives them to the agent when it continues
            state.update(session_id=self.state.get("session_id"), stop_reason=self.state.get("stop_reason"), elevenlabs_credits=int(self.state.get("eleven_credits") or 0), phase="done")
            return {"pro": state, "managed": dict(self.state), **extra, **({"error": error[:500]} if error else {})}
        state = (await store.update(self.rid, self.user, status=status, patch=close))["data"]["pro"]
        text = {"completed": "EditorGPT Pro کار را تمام کرد.", "stopped": "EditorGPT Pro متوقف شد؛ پیام بعدی از همین‌جا ادامه می‌دهد.",
                "failed": "اجرای EditorGPT Pro کامل نشد."}[status]
        await self.emit("tool.completed", tool="pro_agent", message=text)
        await self.emit({"completed": "pro.finished", "stopped": "pro.stopped", "failed": "pro.failed"}[status], spent_credits=state.get("spent_credits", 0))
        if status == "failed":
            await repo.add_message(self.cid, self.user, "assistant", (text + " " + error).strip()[:600], agent_mode="pro")
        if left and status != "stopped":                         # written in the last second, after the agent had finished: its own run, not lost
            from app.studio_flags import generation
            record = await store.create_run(self.cid, self.user, uuid.uuid4().hex, "pro", {
                "text": "\n\n".join(str(i.get("text") or "") for i in left).strip(), "attachment_ids": [a for i in left for a in i.get("attachment_ids") or []]})
            await store.update(record["id"], self.user, patch={"stop_generation": await asyncio.to_thread(generation, self.user, self.cid)})
            return
        await self.emit("work.state", busy=False)

    async def go(self) -> None:
        """One run at a time in a chat: after «Stop» and a new message, two runs on one session would show and charge the same events twice."""
        lock = _CHATS.setdefault(self.cid, asyncio.Lock())
        async with lock: await self._go()

    async def _go(self) -> None:
        attend = None
        try:
            if not self.state.get("begun"):
                from app import credits
                try:
                    account = await credits.account(self.user)
                    budget = None if account.get("unlimited") or not account.get("tracked") else max(0, int(account.get("balance") or 0))
                except Exception:
                    budget = None
                await store.update(self.rid, self.user, patch={"pro": {**(self.record["data"].get("pro") or {}), "model": self.model, "budget_credits": budget, "spent_credits": 0, "phase": "start"}})
                await self.save(begun=True)
                await self.emit("pro.started", model=self.model, budget_credits=budget)
                if not self.state.get("markup"):
                    from app import credits as money
                    await self.save(markup=max(1.0, float(money.settings()["markup"])), credits_per_usd=money.credits_per_usd())      # the admin list turns credits back into real dollars with it
                await self.emit("tool.started", tool="pro_agent", stage="thinking", message="EditorGPT Pro کار را شروع کرد.")
            if not self.state.get("sent") and await self.stopped():
                await self.finish("stopped"); return
            await self.open_session()
            attend = asyncio.create_task(self.attend())
            await self.follow()
            attend.cancel()
            for wait in (0, 2, 3):                               # the files are listed a moment after the agent stops
                await asyncio.sleep(wait)
                if await self.outputs(): break
            if self.stopping: await self.finish("stopped")
            elif self.error or self.state.get("ended"): await self.finish("failed", self.error or "نشست ایجنت بسته شد؛ پیام بعدی نشست تازه‌ای باز می‌کند.")
            else: await self.finish("completed")
        except asyncio.CancelledError:                           # the app is closing: the run stays `running` and continues from its cursor
            raise
        except Exception as exc:
            log.exception("managed run %s failed", self.rid)
            if attend: attend.cancel()
            if self.state.get("session_id") and self.state.get("sending"):       # nobody follows the agent any more: it must not go on spending
                try: await self.interrupt()
                except Exception: log.error("managed run %s: session %s could not be interrupted", self.rid, self.state["session_id"])
            await self.finish("failed", _reason(exc))
        finally:
            if attend: attend.cancel()
            await self.api.close()


def _reason(exc: Exception) -> str:
    if isinstance(exc, ApiError):
        if "credit balance" in str(exc).lower() or exc.status == 402: return "اعتبار حساب Anthropic تمام شده است؛ مدیر باید آن را شارژ کند."
        if exc.status in {401, 403}: return "کلید Anthropic پذیرفته نشد؛ مدیر باید آن را بررسی کند."
        if exc.status in {429, 529}: return "سرویس Claude الان شلوغ است؛ کمی بعد دوباره بفرستید."
        if exc.status == 0: return "ارتباط با سرویس Claude برقرار نشد؛ کمی بعد دوباره بفرستید."
    return "یک خطای داخلی رخ داد؛ کار انجام‌شده محفوظ است و می‌توانید دوباره پیام بدهید."


# ── the loop ─────────────────────────────────────────────────────────────────

_TASKS: dict[str, asyncio.Task] = {}
_CHATS: dict[str, asyncio.Lock] = {}


def _spawn(record: dict) -> None:
    if record["id"] not in _TASKS:
        task = asyncio.create_task(Run(record).go())
        _TASKS[record["id"]] = task
        task.add_done_callback(lambda _: _TASKS.pop(record["id"], None))


async def supervisor() -> None:
    """One per app process (the app has one worker)."""
    try:
        for record in await store.running_pro():
            state = record["data"].get("managed") or {}
            if state.get("begun") and not state.get("closed"):       # a cancelled one too: its session may never have received the Stop
                log.warning("managed run %s continues after a restart", record["id"])
                _spawn(record)
    except Exception:
        log.exception("interrupted Pro runs were not continued")
    while True:
        try:
            record = await store.claim_pro() if configured() else None
            if record:
                _spawn(record); continue
        except asyncio.CancelledError: raise
        except Exception: log.exception("Pro queue not read")
        await asyncio.sleep(1.5)


async def session_log(session: str) -> list[dict]:
    """The session as the administrator page shows it."""
    api = Api()
    try: events = await api.pages(f"/v1/sessions/{session}/events", limit=1000)
    finally: await api.close()
    out = []
    for e in events:
        if e["type"] in {"agent.message", "user.message"}: out.append({"kind": "text", "text": ("کاربر: " if e["type"] == "user.message" else "") + _texts(e.get("content"))[:3000]})
        elif e["type"] in {"agent.tool_use", "agent.mcp_tool_use", "agent.custom_tool_use"}: out.append({"kind": "tool", "name": e.get("name"), "input": _hide(json.dumps(e.get("input"), ensure_ascii=False))[:1500]})
        elif e["type"] in {"agent.tool_result", "agent.mcp_tool_result"}: out.append({"kind": "result", "error": bool(e.get("is_error")), "text": (_hide(_texts(e.get("content"))) or "[تصویر]")[:1200]})
        elif e["type"] == "span.model_request_end":
            u = e.get("model_usage") or {}
            out.append({"kind": "result", "error": bool(e.get("is_error")), "text": "مصرف این قدم: ورودی {:,} · کش‌نویسی {:,} · کش‌خوانی {:,} · خروجی {:,} توکن".format(
                *(int(u.get(k) or 0) for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")))})
        elif e["type"] == "session.error": out.append({"kind": "result", "error": True, "text": str((e.get("error") or {}).get("message") or "")[:1200]})
    return out[-600:]
