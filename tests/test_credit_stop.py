"""Credit runs out: the chat's work stops and is remembered; a top-up continues it once. Pro and Claude need a purchase."""
import asyncio
import json

import pytest
from fastapi import HTTPException

from app import credit_stop, credits, studio_flags
from app import studio_store as s
from app.agents import dispatcher, store


@pytest.fixture(autouse=True)
def local(monkeypatch, tmp_path):
    setup(monkeypatch, tmp_path)


def setup(monkeypatch, tmp_path):
    monkeypatch.setattr(s, "DB_AVAILABLE", False)
    monkeypatch.setattr(s, "ROOT", tmp_path / "studio")
    monkeypatch.setattr(credits, "can_work_sync", lambda user: False)
    sent = []
    async def dispatch(run_id, user, **kw): sent.append(run_id)
    monkeypatch.setattr(dispatcher, "dispatch", dispatch)
    return sent


call = asyncio.run


def chat(mode, status, text="یک ریلز بساز", **data):
    cid = call(s.repo.create_conversation("7"))["id"]
    message = call(s.repo.add_message(cid, "7", "user", text, agent_mode=mode))
    record = call(store.create_run(cid, "7", message["id"], mode, {"text": text, "attachment_ids": ["a1"]}))
    call(store.update(record["id"], "7", status=status, patch=data))
    return cid, record["id"]


def words(cid):
    return [m["content"] for m in call(s.repo.get_conversation(cid, "7"))["messages"]]


def test_a_running_agent_stops_and_continues_its_session_once(monkeypatch, tmp_path):
    sent = setup(monkeypatch, tmp_path)
    cid, rid = chat("pro", "running", managed={"sent": True, "session_id": "s1"})
    before = studio_flags.generation("7", cid)
    assert credit_stop.stop("7", cid) is True
    assert call(store.get_run(rid, "7"))["status"] == "cancelled" and studio_flags.generation("7", cid) == before + 1
    assert credit_stop.waiting("7", cid) and words(cid)[-1] == credit_stop.NOTE
    assert credit_stop.stop("7", cid) is False and words(cid).count(credit_stop.NOTE) == 1          # the last charges of the same work
    call(store.update(rid, "7", patch={"late": [{"text": "رنگش آبی باشد", "attachment_ids": ["b2"]}]}))
    credit_stop._resume_all("7"); credit_stop._resume_all("7")
    assert not credit_stop.waiting("7", cid) and len(sent) == 1 and words(cid).count(credit_stop.BACK) == 1
    fresh = call(store.get_run(sent[0], "7"))
    assert fresh["agent_mode"] == "pro" and fresh["status"] == "queued" and fresh["data"]["stop_generation"] == before + 1
    assert fresh["data"]["request"]["text"] == "ادامه بده\n\nرنگش آبی باشد" and fresh["data"]["request"]["attachment_ids"] == ["b2"]


def test_a_message_the_agent_never_got_is_sent_as_it_was(monkeypatch, tmp_path):
    sent = setup(monkeypatch, tmp_path)
    cid, rid = chat("pro", "queued", text="Make a reel")
    credit_stop.stop("7", cid); assert credit_stop.resume("7", cid) is True
    assert call(store.get_run(sent[0], "7"))["data"]["request"] == {"text": "Make a reel", "attachment_ids": ["a1"]}


def test_a_lite_message_is_taken_up_again(monkeypatch, tmp_path):
    sent = setup(monkeypatch, tmp_path)
    cid, rid = chat("lite", "dispatched")
    with studio_flags.working("7", cid): assert credit_stop.stop("7", cid)
    credit_stop.resume("7", cid)
    assert len(sent) == 1 and call(store.get_run(sent[0], "7"))["data"]["request"]["text"] == "یک ریلز بساز"


def test_finished_work_is_left_alone(monkeypatch, tmp_path):
    setup(monkeypatch, tmp_path)
    cid, rid = chat("lite", "dispatched")
    assert credit_stop.stop("7", cid) is False and not credit_stop.waiting("7", cid) and credit_stop.NOTE not in words(cid)


def test_a_film_goes_on_and_its_agent_keeps_waiting_for_it(monkeypatch, tmp_path):
    sent = setup(monkeypatch, tmp_path)
    from app import motion_graphic
    started = []
    cid, rid = chat("medium", "waiting_job")
    call(s.repo.set_conversation(cid, "7", state={"motion": {"motion_id": "abc"}}))
    film = {"status": next(iter(motion_graphic.ACTIVE)), "running_change": "رنگ را عوض کن"}
    monkeypatch.setattr(motion_graphic, "locate", lambda mid, user: tmp_path)
    monkeypatch.setattr(motion_graphic, "load", lambda d: film)
    monkeypatch.setattr(motion_graphic, "stop", lambda d: film.update(status="failed"))
    monkeypatch.setattr(motion_graphic, "start", lambda d, change="": started.append(change))
    assert credit_stop.stop("7", cid) and film["status"] == "failed"
    credit_stop.resume("7", cid)
    assert started == ["رنگ را عوض کن"] and sent == [] and call(store.get_run(rid, "7"))["status"] == "waiting_job"


def test_a_top_up_in_the_same_second_continues_at_once(monkeypatch, tmp_path):
    sent = setup(monkeypatch, tmp_path)
    monkeypatch.setattr(credits, "can_work_sync", lambda user: True)
    cid, rid = chat("pro", "running", managed={"sent": True})
    credit_stop.stop("7", cid)
    assert len(sent) == 1 and not credit_stop.waiting("7", cid)


def test_a_charge_that_empties_the_balance_stops_the_chat(monkeypatch, tmp_path):
    setup(monkeypatch, tmp_path)
    hit = []
    monkeypatch.setattr(credit_stop, "exhausted", lambda *a: hit.append(a))
    monkeypatch.setattr(credits, "_usable", lambda user: True)
    left = {"v": 5}
    async def apply(user, amount, kind, *, fields=None): return left["v"]
    monkeypatch.setattr(credits, "apply", apply)
    record = lambda: {"id": "r", "user_id": "7", "route": "x", "endpoint": "chat", "actual_model": "claude-opus-5-5", "status": "success", "input_tokens": 1000,
                      "output_tokens": 100, "conversation_id": "c1", "project_id": "p1"}
    credits.charge(record()); assert hit == []
    left["v"] = -3; credits.charge(record()); assert hit == [("7", "c1", "p1")]
    monkeypatch.setattr(credits, "can_work_sync", lambda user: True)          # unlimited, or the limit is switched off
    credits.charge(record()); assert len(hit) == 1


def test_free_people_get_the_purchase_message_for_pro_and_claude(monkeypatch, tmp_path):
    setup(monkeypatch, tmp_path)
    paid = {"v": False}
    async def is_paid(user): return paid["v"]
    monkeypatch.setattr(credits, "is_paid", is_paid)
    call(credits.require_paid("7", "lite")); call(credits.require_paid("7", None))
    for engine in ("pro", "claude"):
        with pytest.raises(HTTPException) as e: call(credits.require_paid("7", engine))
        assert e.value.status_code == 402 and json.loads(json.dumps(e.value.detail))["code"] == "paid_engine" and str(e.value.detail) == credits.PAID_MESSAGE
    paid["v"] = True; call(credits.require_paid("7", "pro"))
