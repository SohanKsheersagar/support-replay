from collections import OrderedDict

import pytest
from fastapi.testclient import TestClient

from app import cases, chat_models, gemini, limits, memory, store
from app.main import app


@pytest.fixture
def browser(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "memory.db")
    monkeypatch.setattr(limits, "_WINDOWS", OrderedDict())
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    monkeypatch.setenv("SUPPORT_REPLAY_CHAT_PROVIDER", "groq")
    monkeypatch.setenv("SUPPORT_REPLAY_TRANSCRIPTION_PROVIDER", "off")
    monkeypatch.setattr(memory, "schedule", memory.compact)
    store.initialize()
    with TestClient(app) as client:
        yield client


def seed(browser, count=10):
    sid = browser.post("/api/sessions", json={"customer_id": "arjun"}).json()["session_id"]
    session = cases.identity(sid)
    with store.connect() as db:
        for index in range(count):
            text = "My name is Tara." if index == 0 else f"Support question {index}"
            cases.record(db, session, None, "customer", "voice", "customer", {"text": text}, cases.now())
            cases.record(db, session, None, "reply", "voice", "ai", {"answer": f"Support reply {index}"}, cases.now())
    return sid


def test_model_recalls_name_after_compaction_and_transcript_stays_intact(browser, monkeypatch):
    summaries = []

    def generate(_instructions, packet, _max_tokens, tools=()):
        if not tools:
            summaries.append(packet)
            assert packet["earlier_turns"][0]["text"] == "My name is Tara."
            return gemini.Reply("The caller introduced herself as Tara.", None, 1)
        source = packet["earlier_summary"] or packet["recent_conversation"][0]["text"]
        assert "Tara" in source
        return gemini.Reply("You told me your name is Tara.", None, 1)

    monkeypatch.setattr(chat_models, "generate", generate)
    sid = seed(browser)
    for _ in range(2):
        reply = browser.post("/api/turn", json={"session_id": sid, "text": "What is my name?"}).json()
        assert "Tara" in reply["answer"]
    assert len(summaries) == 1
    review = browser.get("/api/review", params={"session_id": sid}).json()
    assert len(review["events"]) == 24
    assert review["events"][0]["detail"]["text"] == "My name is Tara."
    assert memory.context(sid)["earlier_summary"] == "The caller introduced herself as Tara."


def test_failed_compaction_keeps_pending_history_available_and_retries(browser):
    sid = seed(browser)

    def unavailable(*_args):
        raise TimeoutError("Synthetic provider outage")

    first = memory.context(sid, unavailable)
    assert first["earlier_summary"] == ""
    assert first["recent_conversation"][0]["text"] == "My name is Tara."
    memory.context(sid, lambda *_args: "The caller introduced herself as Tara.")
    second = memory.context(sid)
    assert second["earlier_summary"] == "The caller introduced herself as Tara."
    assert len(second["recent_conversation"]) == 12


def test_next_batch_merges_the_previous_summary(browser):
    sid = seed(browser)
    memory.context(sid, lambda *_args: "The caller introduced herself as Tara.")
    session = cases.identity(sid)
    with store.connect() as db:
        for index in range(4):
            cases.record(db, session, None, "customer", "chat", "customer", {"text": f"New question {index}"}, cases.now())
            cases.record(db, session, None, "reply", "chat", "ai", {"answer": f"New reply {index}"}, cases.now())

    def merge(_instructions, packet):
        assert packet["previous_summary"] == "The caller introduced herself as Tara."
        assert len(packet["earlier_turns"]) == 8
        assert packet["earlier_turns"][0]["text"] == "Support question 4"
        return "The caller introduced herself as Tara and asked for support."

    memory.context(sid, merge)
    fresh = memory.context(sid)
    assert fresh["earlier_summary"] == "The caller introduced herself as Tara and asked for support."
    assert len(fresh["recent_conversation"]) == 12


def test_workspace_reset_drops_summary_and_prevents_an_inflight_summary_returning(browser):
    sid = seed(browser)
    memory.context(sid, lambda *_args: "The caller introduced herself as Tara.")
    assert memory.context(sid)["earlier_summary"]
    sid = seed(browser)

    def reset_during_generation(*_args):
        store.reset_workspace(sid)
        return "The caller introduced herself as Tara."

    memory.context(sid, reset_during_generation)
    with store.connect() as db:
        assert db.execute("SELECT count(*) FROM conversation_summaries").fetchone()[0] == 0
    assert memory.context(sid)["recent_conversation"] == []
