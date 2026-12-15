from collections import OrderedDict

import pytest
from fastapi.testclient import TestClient

from app import cases, chat_models, gemini, groq_voice, limits, speech, store, store_policy
from app.main import app


@pytest.fixture
def browser(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "policy.db")
    monkeypatch.setattr(cases, "now", lambda: "2026-12-15T10:00:00+05:30")
    monkeypatch.setattr(limits, "_WINDOWS", OrderedDict())
    for variable in ("OPENAI_API_KEY", "GROQ_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setattr(speech, "warm", lambda: None)
    store.initialize()
    with TestClient(app) as client:
        yield client


def session(browser, customer="rhea"):
    return browser.post("/api/sessions", json={"customer_id": customer}).json()["session_id"]


def turn(browser, sid, text, **settings):
    response = browser.post("/api/turn", json={"session_id": sid, "text": text, **settings})
    response.raise_for_status()
    return response.json()


def condition(browser, sid, order, value):
    return turn(browser, sid, value, action="return_condition", order_id=order, condition=value)


def test_guided_handbook_shows_rules_beyond_returns(browser):
    result = turn(browser, session(browser), "Store policies", action="policy")
    assert result["answer"] == store_policy.answer("overview")
    assert all(text in result["answer"] for text in ("14 days", "unworn", "factory sealed", "Final-sale", "carrier scan",
                                                     "human review", "store wallet", "security code"))


@pytest.mark.parametrize(("order", "negative", "affirmative"), [("40751", "used", "unused"), ("40752", "opened", "sealed")])
def test_ineligible_conditions_block_returns_across_sessions(browser, order, negative, affirmative):
    sid = session(browser)
    request = turn(browser, sid, "I’d like a return.", action="return", order_id=order)
    assert request["condition_prompt"]["order_id"] == order and not request.get("refund_offer")
    denied = condition(browser, sid, order, negative)
    assert denied["return_decision"]["status"] == "condition_denied"
    correction = condition(browser, session(browser), order, affirmative)
    assert correction["return_decision"]["status"] == "condition_denied" and not correction.get("refund_offer")
    assert not turn(browser, sid, "Store wallet").get("refund")
    with store.connect() as db:
        assert db.execute("SELECT count(*) FROM refunds").fetchone()[0] == 0


def test_headphones_need_the_seal_and_unused_attestation(browser):
    sid = session(browser)
    unverified = condition(browser, sid, "40752", "unused")
    assert unverified["return_decision"]["status"] == "condition_needed"
    assert not unverified.get("refund_offer")
    approved = condition(browser, sid, "40752", "sealed")
    assert approved["return_decision"]["status"] == "eligible" and "December 27" in approved["answer"]
    result = turn(browser, sid, "Store wallet")
    assert result["refund"]["status"] == "simulated_pending"


def test_day_fourteen_is_inclusive_but_refund_write_rechecks_expiry(browser, monkeypatch):
    sid = session(browser)
    monkeypatch.setattr(cases, "now", lambda: "2026-12-26T18:29:59+00:00")
    offer = condition(browser, sid, "40751", "unused")
    assert offer["refund_offer"]["order_id"] == "40751" and "December 26" in offer["answer"]
    monkeypatch.setattr(cases, "now", lambda: "2026-12-26T18:30:00+00:00")
    denied = turn(browser, sid, "Store wallet")
    assert "14-day return window closed on December 26" in denied["answer"] and not denied.get("refund")
    with store.connect() as db:
        assert db.execute("SELECT count(*) FROM refunds").fetchone()[0] == 0


def test_voice_policy_uses_the_exact_handbook_without_a_second_model_call(browser, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "fixture")
    monkeypatch.setenv("SUPPORT_REPLAY_CHAT_PROVIDER", "groq")
    monkeypatch.setenv("SUPPORT_REPLAY_TRANSCRIPTION_PROVIDER", "groq")
    calls = []

    def generate(_instructions, packet, _budget, tools=()):
        calls.append(bool(tools))
        return gemini.Reply("", ("get_store_policy", {"topic": "returns"}), 1)

    async def transcribe(_pcm):
        return "What are the rules for returns and opened headphones?"

    monkeypatch.setattr(chat_models, "generate", generate)
    monkeypatch.setattr(groq_voice, "transcribe", transcribe)
    monkeypatch.setattr(speech, "render", lambda _: b"\0\0" * 480)
    sid = session(browser)
    with browser.websocket_connect(f"/ws/voice/{sid}") as call:
        assert call.receive_json()["type"] == "ready"
        call.send_json({"type": "start"})
        assert call.receive_json()["type"] == "listening"
        for _ in range(8):
            call.send_bytes(b"\1\0" * 480)
        call.send_json({"type": "commit"})
        assert call.receive_json()["type"] == "transcribing"
        assert call.receive_json()["type"] == "transcript"
        assert call.receive_json()["text"] == store_policy.answer("returns")
        assert call.receive_bytes()[4:] == b"\0\0" * 480
        call.send_json({"type": "end"})
    assert calls == [True]


def test_live_condition_requires_current_caller_evidence(browser, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "fixture")
    monkeypatch.setenv("SUPPORT_REPLAY_CHAT_PROVIDER", "groq")

    def generate(_instructions, packet, _budget, tools=()):
        return gemini.Reply("", ("report_return_condition", {
            "order_id": "40752", "condition": "sealed", "evidence": "The factory seal is intact. I haven't used them.",
        }), 1)

    monkeypatch.setattr(chat_models, "generate", generate)
    sid = session(browser)
    unknown = turn(browser, sid, "Could I return my headphones?")
    assert unknown["condition_prompt"] and not unknown.get("refund_offer")
    verified = turn(browser, sid, "The factory seal is intact. I haven't used them.")
    assert verified["refund_offer"]["order_id"] == "40752"
