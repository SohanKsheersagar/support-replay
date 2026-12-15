from collections import OrderedDict

import pytest
from fastapi.testclient import TestClient

from app import carrier, cases, chat_models, gemini, limits, store
from app.main import app


@pytest.fixture
def browser(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "overdue.db")
    monkeypatch.setattr(limits, "_WINDOWS", OrderedDict())
    monkeypatch.setattr(cases, "now", lambda: "2026-12-15T10:00:00+05:30")
    monkeypatch.setenv("GROQ_API_KEY", "fixture-key")
    monkeypatch.setenv("SUPPORT_REPLAY_CHAT_PROVIDER", "groq")
    monkeypatch.setenv("SUPPORT_REPLAY_TRANSCRIPTION_PROVIDER", "off")
    store.initialize()
    with TestClient(app) as client:
        yield client


def test_live_delay_reply_uses_verified_facts_and_keeps_the_charger_context(browser, monkeypatch):
    requests = []

    def generate(_instructions, packet, _budget, tools=()):
        if tools:
            if packet["caller"] == "Track the charger":
                return gemini.Reply("", ("get_order_status", {"order_id": "20532"}), 1)
            assert packet["last_order_id"] == "20532"
            return gemini.Reply("", ("get_delivery_delay", {"order_id": "previous"}), 1)
        requests.append(packet)
        wording = ("Your charger left Hyderabad and is still marked as shipped. It missed the December 14 estimate."
                   if len(requests) == 1 else
                   "I know you were expecting it by December 14. The carrier hasn't said what held it up or given a new date.")
        return gemini.Reply(wording, None, 1)

    monkeypatch.setattr(chat_models, "generate", generate)
    sid = browser.post("/api/sessions", json={"customer_id": "arjun"}).json()["session_id"]
    first = browser.post("/api/turn", json={"session_id": sid, "text": "Track the charger"}).json()
    question = "Today is December 15th. Why is it delayed?"
    reply = browser.post("/api/turn", json={"session_id": sid, "text": question}).json()
    assert first["answer"].startswith("Your charger left Hyderabad")
    assert reply["answer"].startswith("I know you were expecting it by December 14.")
    assert "hasn't said what held it up or given a new date" in reply["answer"]
    assert reply["order"]["status"] == "shipped" and not reply.get("ticket")
    assert requests[-1]["caller"] == question
    assert requests[-1]["recent_conversation"][-1]["text"] == first["answer"]
    assert "estimate has passed" in requests[-1]["verified_delivery_facts"]["estimate"]
    events = browser.get("/api/review", params={"session_id": sid}).json()["events"]
    assert events[-1]["detail"]["answer"] == reply["answer"]


@pytest.mark.parametrize("wording", ["Your package will arrive Dec 19.",
                                     "The old estimate passed. I issued you a refund."])
def test_invalid_generated_wording_falls_back_to_verified_delay_answer(browser, monkeypatch, wording):
    def generate(_instructions, _packet, _budget, tools=()):
        if tools:
            return gemini.Reply("", ("get_delivery_delay", {"order_id": "20532"}), 1)
        return gemini.Reply(wording, None, 1)

    monkeypatch.setattr(chat_models, "generate", generate)
    sid = browser.post("/api/sessions", json={"customer_id": "arjun"}).json()["session_id"]
    reply = browser.post("/api/turn", json={"session_id": sid, "text": "Why is the charger late?"}).json()
    assert reply["answer"].startswith("The carrier hasn’t shared a reason")
    assert "Dec 19" not in reply["answer"]
    assert "issued you a refund" not in reply["answer"]
    assert "new delivery estimate" in reply["answer"]


def test_overdue_followup_avoids_a_status_repeat_if_the_wording_model_is_unavailable(browser, monkeypatch):
    def generate(_instructions, _packet, _budget, tools=()):
        if tools:
            return gemini.Reply("", ("get_order_status", {"order_id": "20532"}), 1)
        raise TimeoutError("Synthetic wording outage")

    monkeypatch.setattr(chat_models, "generate", generate)
    sid = browser.post("/api/sessions", json={"customer_id": "arjun"}).json()["session_id"]
    first = browser.post("/api/turn", json={"session_id": sid, "text": "Track the charger"}).json()
    followup = browser.post("/api/turn", json={"session_id": sid, "text": "Why is it late?"}).json()
    assert first["answer"].startswith("The carrier lists") and followup["answer"].startswith("The carrier hasn’t shared a reason")
    assert followup["outcome"] == "resolved" and followup["order"]["id"] == "20532"


@pytest.mark.parametrize(("eta", "updated", "before", "after"), [
    ("Dec 14", "2026-12-12T08:05:00+05:30", "2026-12-14T23:59:00+05:30", "2026-12-15T00:00:00+05:30"),
    ("4–7 p.m.", "2026-12-12T10:15:00+05:30", "2026-12-12T18:59:00+05:30", "2026-12-12T19:00:00+05:30"),
    ("Jan 2", "2026-12-29T10:15:00+05:30", "2027-01-02T23:59:00+05:30", "2027-01-03T00:00:00+05:30"),
])
def test_delivery_estimate_expires_at_the_right_local_time(eta, updated, before, after):
    order = {"eta": eta, "updated_at": updated, "item": "charger", "status": "shipped", "last_event": "Departed Hyderabad"}
    assert not carrier.facts(order, before)["overdue"]
    assert carrier.facts(order, after)["overdue"]
