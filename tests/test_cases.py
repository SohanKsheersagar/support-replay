import sqlite3

from fastapi.testclient import TestClient
import pytest

from app import cases, store, turns
from app.main import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "cases.db")
    store.initialize()
    with TestClient(app) as connection:
        yield connection


def session(client, customer="meera"):
    return client.post("/api/sessions", json={"customer_id": customer}).json()["session_id"]


def chat(client, session_id, text, **settings):
    response = client.post("/api/turn", json={"session_id": session_id, "text": text, **settings})
    assert response.status_code == 200
    return response.json()


def test_voice_follow_up_in_chat_and_verified_human_resolution(client):
    first_session = session(client)
    voice = turns.run(first_session, "My kitchen appliance never arrived", "voice",
                      timestamp="2026-12-12T10:00:00+00:00", actor="ai")
    second_session = session(client)
    followup = turns.run(second_session, "Any update on the same parcel?", "chat", order_id="30641",
                         timestamp="2026-12-13T10:00:00+00:00")
    assert followup["case_id"] == voice["case_id"]
    assert followup["ticket"]["id"] == voice["ticket"]["id"]
    query = {"session_id": second_session}
    before = client.get("/api/review", params=query).json()
    assert before["metrics"]["repeat_contacts"] == 1
    assert before["metrics"]["open_handoffs"] == 1
    request = {**query, "case_id": voice["case_id"]}
    assert client.post("/api/replacement", json=request).status_code == 200
    assert client.post("/api/replacement", json=request).status_code == 200
    after = client.get("/api/review", params=query).json()
    assert after["metrics"]["verified_human_assisted_resolutions"] == 1
    assert after["metrics"]["open_handoffs"] == 0
    events = [event for event in after["events"] if event["kind"] == "replacement_dispatched"]
    assert len(events) == 1 and events[0]["detail"]["ticket_id"] == voice["ticket"]["id"]
    tracking = chat(client, second_session, "Track 30641")
    assert tracking["case_id"] != voice["case_id"]


def test_carrier_and_ticket_outages_expose_only_verified_information(client, monkeypatch):
    sid = session(client)
    carrier = chat(client, sid, "Track 30641", fault="carrier_timeout")
    assert carrier["outcome"] == "unresolved"
    assert carrier["tools"][0]["error"] == "carrier_timeout"
    assert "last verified scan" in carrier["answer"]
    failed = chat(client, sid, "My appliance never arrived", order_id="30641", fault="ticket_write")
    assert "ticket" not in failed and "SR-" not in failed["answer"]
    recovered = chat(client, sid, "I didn't receive my kitchen appliance", fault="ticket_response_lost")
    assert recovered["ticket_recovery"] == "recovered_persisted_ticket"
    retry = chat(client, sid, "I didn't receive my kitchen appliance")
    assert retry["ticket"]["id"] == recovered["ticket"]["id"]
    assert retry["created"] is False
    with store.connect() as db:
        assert db.execute("SELECT count(*) FROM tickets").fetchone()[0] == 1

    def fail_write(*_args):
        raise sqlite3.OperationalError("database unavailable")

    monkeypatch.setattr(store, "create_ticket", fail_write)
    uncertain = chat(client, sid, "I'd like to request a refund for my water bottle")
    assert uncertain["failure"] == "ticket_uncertain"
    assert "ticket" not in uncertain and "SR-" not in uncertain["answer"]


def test_refund_intent_order_disambiguation_and_account_switch(client):
    sid = session(client, "priya")
    assert chat(client, sid, "Where is my order?")["tools"] == []
    assert chat(client, sid, "Track one zero four two one")["order"]["id"] == "10421"
    declined = chat(client, sid, "I don't want a refund, just track my running shoes")
    assert "ticket" not in declined and declined["outcome"] == "resolved"
    refund = chat(client, sid, "I'd like a refund for my running shoes")
    assert refund["outcome"] == "handed_off"
    assert refund["tools"][1]["arguments"]["issue_type"] == "refund"
    other = session(client, "meera")
    assert chat(client, other, "Track 10421")["failure"] == "order_unavailable"
    assert client.post("/api/replacement", json={
        "session_id": other, "case_id": refund["case_id"],
    }).status_code == 409


def test_status_change_without_dispatch_does_not_verify_resolution(client):
    sid = session(client)
    reply = chat(client, sid, "30641 never arrived")
    with store.connect() as db:
        db.execute("UPDATE tickets SET status = 'completed' WHERE id = ?", (reply["ticket"]["id"],))
    assert cases.review(cases.identity(sid))["metrics"]["verified_human_assisted_resolutions"] == 0
    assert cases.review(cases.identity(sid))["metrics"]["open_handoffs"] == 1


def test_negating_missing_parcel_does_not_open_a_ticket(client):
    sid = session(client)
    for text in ("My kitchen appliance isn't missing. I just want to track it.",
                 "No missing parcel. I just want tracking for the kitchen appliance."):
        result = chat(client, sid, text)
        assert result["outcome"] == "resolved"
        assert result["order"]["id"] == "30641"
        assert "ticket" not in result


def test_followup_after_verified_dispatch_returns_evidence_without_another_ticket(client):
    sid = session(client)
    handoff = chat(client, sid, "My kitchen appliance never arrived.")
    replacement = client.post("/api/replacement", json={"session_id": sid, "case_id": handoff["case_id"]})
    assert replacement.status_code == 200

    followup = chat(client, session(client), "Any update on the same parcel?", order_id="30641")
    assert followup["outcome"] == "resolved"
    assert followup["replacement"]["ticket_id"] == handoff["ticket"]["id"]
    assert followup["tools"] == []
    with store.connect() as db:
        assert db.execute("SELECT count(*) FROM tickets").fetchone()[0] == 1


def test_model_routes_explicit_dispute_to_human_queue(client, monkeypatch):
    from app import chat_models, gemini, providers

    monkeypatch.setenv("GROQ_API_KEY", "fixture-groq")
    monkeypatch.setattr(chat_models, "generate", lambda *_: gemini.Reply(
        "", ("create_support_ticket", {"order_id": "30641", "issue_type": "missing_delivery"}), 2))
    sid = session(client)
    result = providers.live_turn(
        cases.identity(sid), "It says delivered but there's no package for 30641", "voice", version="dispute-1",
    )
    assert result["actor"] == "ai"
    assert result["outcome"] == "handed_off"
    assert result["ticket"]["id"]


def test_model_cannot_attach_an_unrelated_missing_subject_to_a_selected_order(client, monkeypatch):
    from app import chat_models, gemini, providers

    monkeypatch.setenv("GROQ_API_KEY", "fixture-groq")
    monkeypatch.setattr(chat_models, "generate", lambda *_: gemini.Reply(
        "", ("create_support_ticket", {"order_id": "30641", "issue_type": "missing_delivery"}), 2))
    result = providers.live_turn(cases.identity(session(client)), "My taxi never arrived.", "voice", "30641")
    assert "Which order" in result["answer"] and not result["tools"]
    with store.connect() as db:
        assert db.execute("SELECT count(*) FROM tickets").fetchone()[0] == 0


def test_carrier_lookup_on_active_dispute_preserves_existing_handoff(client, monkeypatch):
    from app import chat_models, gemini, providers

    first = chat(client, session(client), "My kitchen appliance never arrived.")
    sid = session(client)
    monkeypatch.setenv("GROQ_API_KEY", "fixture-groq")
    monkeypatch.setattr(chat_models, "generate", lambda *_: gemini.Reply(
        "", ("get_order_status", {"order_id": "30641"}), 2))
    result = providers.live_turn(cases.identity(sid), "Any progress on the same parcel?", "voice")
    assert result["ticket"]["id"] == first["ticket"]["id"] and not result["created"]
