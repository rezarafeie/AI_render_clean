import json

from brain import lm_direct


def _cfg(*ids):
    return {"enabled": True, "providers": [{"id": pid, "title": pid, "enabled": True, "base_url": "https://x", "model": "m", "format": "openai",
                                            "extra_header_name": "", "prefer_stream": False} for pid in ids], "stt": {}}


def test_an_explicit_only_provider_is_never_a_fallback(monkeypatch):
    monkeypatch.setattr(lm_direct, "config", lambda: _cfg("jarvis", "openai", "openrouter"))
    monkeypatch.setattr(lm_direct, "key_for", lambda pid: "k")
    assert [p["id"] for p in lm_direct.usable()] == ["jarvis", "openai"]                    # every ordinary call: OpenRouter is not offered
    assert [p["id"] for p in lm_direct.usable(include_explicit=True)] == ["jarvis", "openai", "openrouter"]
    asked = []

    def fake_call(provider, model, *a, **k):
        asked.append((provider["id"], model))
        raise lm_direct.DirectError("stop here")
    monkeypatch.setattr(lm_direct, "_call", fake_call, raising=False)
    for only, expected in ((None, {"jarvis", "openai"}), (["openrouter"], {"openrouter"})):
        seen = []
        for provider in lm_direct.usable(include_explicit=any(lm_direct.PROVIDERS.get(p, {}).get("explicit_only") for p in (only or ()))):
            if only and provider["id"] not in only:
                continue
            seen.append(provider["id"])
        assert set(seen) == expected
    assert lm_direct.model_for({"id": "openrouter", "format": "openai", "model": lm_direct.PROVIDERS["openrouter"]["model"]},
                               ["custom:CLAUDE_OPUS_5_5#jarvis-all-models"]) == "nvidia/nemotron-3.5-super-vl:free"


def test_only_a_marked_conversation_is_sent_to_the_test_provider(tmp_path, monkeypatch):
    from app.config import settings
    from brain.lm_gateway import conversation_context
    import creative.claude_motion as cm
    monkeypatch.setattr(settings, "JOBS_DIR", str(tmp_path))
    (tmp_path / "model_tests.json").write_text(json.dumps({"chat-under-test": "openrouter", "bad": "../etc"}))
    for conversation, expected in (("chat-under-test", ["openrouter"]), ("someone-else", None), ("bad", None), (None, None)):
        token = conversation_context.set(conversation)
        try:
            assert cm._test_providers() == expected
        finally:
            conversation_context.reset(token)
    (tmp_path / "model_tests.json").unlink()
    token = conversation_context.set("chat-under-test")
    try:
        assert cm._test_providers() is None                                                   # no registry: nothing changes
    finally:
        conversation_context.reset(token)


def test_every_chat_call_of_a_marked_conversation_is_limited_to_the_test_provider(tmp_path, monkeypatch):
    from app.config import settings
    from brain import lm_gateway as gw
    monkeypatch.setattr(settings, "JOBS_DIR", str(tmp_path))
    (tmp_path / "model_tests.json").write_text(json.dumps({"under-test": "openrouter"}))
    for conversation, expected in (("under-test", ["openrouter"]), ("other-chat", None), (None, None)):
        token = gw.conversation_context.set(conversation)
        try:
            assert gw.model_test_providers() == expected
        finally:
            gw.conversation_context.reset(token)
