from fastapi.testclient import TestClient

from app import chat_models, gemini, groq_voice, limits, speech, store
from app.main import app


def test_live_missing_delivery_uses_case_review_and_never_offers_a_return(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "missing.db")
    monkeypatch.setenv("GROQ_API_KEY", "fixture-key")
    monkeypatch.setenv("SUPPORT_REPLAY_CHAT_PROVIDER", "groq")
    monkeypatch.setenv("SUPPORT_REPLAY_TRANSCRIPTION_PROVIDER", "groq")
    monkeypatch.setattr(speech, "warm", lambda: None)
    monkeypatch.setattr(speech, "render", lambda _: b"\0\0" * 480)
    monkeypatch.setattr(limits, "_WINDOWS", type(limits._WINDOWS)())
    store.initialize()

    tracking = gemini.Reply("", ("get_order_status", {"order_id": "30641"}), 1)
    unverified = gemini.Reply("Would you like me to process a replacement or a refund?", None, 1)
    greeting = gemini.Reply("", ("conversational_reply", {"text": "I'm doing well, thanks."}), 1)
    report = gemini.Reply("", ("support_request", {
        "action": "missing_delivery", "order_id": "30641", "destination": None,
    }), 1)
    refund = gemini.Reply("", ("support_request", {
        "action": "refund_info", "order_id": "previous", "destination": None,
    }), 1)
    decisions = iter([tracking, unverified, greeting, report, refund])

    def generate(_instructions, packet, _tokens, tools=()):
        if tools:
            decision = next(decisions)
            if decision is report or decision is refund:
                assert packet["last_order_id"] == "30641"
            return decision
        return gemini.Reply(packet["verified_result"], None, 1)

    monkeypatch.setattr(chat_models, "generate", generate)

    async def transcribe(_pcm):
        return "I've checked everywhere. It never reached me."

    monkeypatch.setattr(groq_voice, "transcribe", transcribe)
    with TestClient(app) as client:
        session_id = client.post("/api/sessions", json={"customer_id": "meera"}).json()["session_id"]

        def say(text, **settings):
            result = client.post("/api/turn", json={"session_id": session_id, "text": text, **settings})
            result.raise_for_status()
            return result.json()

        assert say("Where is order 30641?")["order"]["status"] == "delivered"
        outage = say("I checked around but still don't have it.", fault="reasoning_unavailable")
        assert outage["review_order_id"] == "30641" and not outage.get("ticket")
        unsafe = say("It wasn't there either.")
        assert unsafe["review_order_id"] == "30641" and unsafe["answer"] != unverified.text
        assert not unsafe["tools"]
        assert say("How are you?")["answer"] == "I'm doing well, thanks."
        with client.websocket_connect(f"/ws/voice/{session_id}") as call:
            assert call.receive_json()["type"] == "ready"
            call.send_json({"type": "start"})
            assert call.receive_json()["type"] == "listening"
            for _ in range(8):
                call.send_bytes(b"\1\0" * 480)
            call.send_json({"type": "commit"})
            assert call.receive_json()["type"] == "transcribing"
            assert call.receive_json()["text"] == "I've checked everywhere. It never reached me."
            handoff = call.receive_json()
            assert handoff["type"] == "reply" and handoff["handoff"]
            assert call.receive_bytes()[4:] == b"\0\0" * 480
            while (event := call.receive()).get("bytes"):
                pass
            assert "reply_done" in event["text"]
            call.send_json({"type": "end"})
            assert call.receive_json()["type"] == "ended"
        preference = say("I would prefer a refund.")
        assert preference["ticket"]["id"] in handoff["text"]
        assert preference["outcome"] == "handed_off"
        assert not preference.get("refund_offer") and not preference.get("refund")
    with store.connect() as db:
        assert db.execute("SELECT count(*) FROM tickets").fetchone()[0] == 1
        assert db.execute("SELECT count(*) FROM refunds").fetchone()[0] == 0
