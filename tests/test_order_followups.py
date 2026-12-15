from collections import OrderedDict

import pytest
from fastapi.testclient import TestClient

from app import chat_models, gemini, groq_voice, limits, speech, store, support
from app.main import app


@pytest.fixture
def browser(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "followups.db")
    monkeypatch.setattr(limits, "_WINDOWS", OrderedDict())
    monkeypatch.setenv("GROQ_API_KEY", "fixture-key")
    monkeypatch.setenv("SUPPORT_REPLAY_CHAT_PROVIDER", "groq")
    monkeypatch.setenv("SUPPORT_REPLAY_TRANSCRIPTION_PROVIDER", "groq")
    monkeypatch.setattr(speech, "warm", lambda: None)
    store.initialize()
    with TestClient(app) as client:
        yield client


def session(browser, customer="arjun"):
    return browser.post("/api/sessions", json={"customer_id": customer}).json()["session_id"]


def say(browser, sid, text):
    response = browser.post("/api/turn", json={"session_id": sid, "text": text})
    response.raise_for_status()
    return response.json()


def decision(action, order_id=None):
    return gemini.Reply("", ("support_request", {"action": action, "order_id": order_id, "destination": None}), 1)


def route_only(answers):
    def generate(_instructions, _packet, _max_tokens, tools=()):
        return next(answers) if tools else gemini.Reply("", None, 1)

    return generate


def test_chat_lists_owned_orders_and_keeps_headphones_context(browser, monkeypatch):
    answers = iter([decision("tracking"), decision("list_orders"), decision("tracking", "20531"),
                    decision("carrier_update_time", "previous"), decision("repeat"), decision("refund", "previous")])
    packets = []

    def generate(_instructions, packet, _max_tokens, tools=()):
        if not tools:
            if packet["request"] == "tracking" and packet["order_choices"]:
                choices = ", ".join(order["item"] for order in packet["order_choices"])
                return gemini.Reply(f"Which item are you checking: {choices}?", None, 1)
            if packet["request"] == "list_orders":
                return gemini.Reply("Your most recent order is the **charger**, 20532.\n"
                                    "You also have the **screen protector**, 20533, and headphones, 20531.", None, 1)
            return gemini.Reply("", None, 1)
        packets.append(packet)
        return next(answers)

    monkeypatch.setattr(chat_models, "generate", generate)
    sid = session(browser)
    assert say(browser, sid, "Where's my order?")["answer"] == "Which item are you checking: charger, screen protector, headphones?"
    listing = say(browser, sid, "Can you list all my orders?")
    assert [order["id"] for order in listing["orders"]] == ["20532", "20533", "20531"]
    assert listing["answer"].startswith("Your most recent order is the charger, 20532.")
    assert "headphones, 20531" in listing["answer"] and "10421" not in listing["answer"]
    assert listing["pending_order_action"] == "tracking"
    assert "delayed" in say(browser, sid, "I meant my headphones.")["answer"]
    update = say(browser, sid, "When was this updated?")
    assert update["answer"] == "The last carrier update for your headphones was December 11, 2026, at 6:20 p.m. India Standard Time."
    assert update["tools"][0]["result"]["updated_at"] == "2026-12-11T18:20:00+05:30"
    repeated = say(browser, sid, "Could you repeat the time?")
    assert repeated["answer"] == update["answer"] and not repeated["tools"]
    refund = say(browser, sid, "Will I get a refund for this?")
    assert "refund for your headphones" in refund["answer"] and not refund["tools"]
    assert [packet["last_order_id"] for packet in packets] == [None, None, None, "20531", "20531", "20531"]
    with store.connect() as db:
        assert db.execute("SELECT count(*) FROM tickets").fetchone()[0] == 0


def test_order_reference_does_not_carry_over_to_a_new_session(browser, monkeypatch):
    answers = iter([decision("tracking", "20531"), decision("carrier_update_time", "previous")])
    monkeypatch.setattr(chat_models, "generate", route_only(answers))
    assert say(browser, session(browser), "Track my headphones")["order"]["id"] == "20531"
    reply = say(browser, session(browser), "When was this updated?")
    assert "Which order" in reply["answer"] and not reply["tools"]


@pytest.mark.parametrize("updated", [None, "unknown", "2026-12-11T18:20:00"])
def test_unknown_carrier_update_time_does_not_guess(updated):
    assert support.latest_update({"updated_at": updated})[1] == "unresolved"


def test_carrier_outage_labels_the_saved_timestamp(browser, monkeypatch):
    monkeypatch.setattr(chat_models, "generate", lambda *_args: decision("carrier_update_time", "20531"))
    sid = session(browser)
    reply = browser.post("/api/turn", json={"session_id": sid, "text": "When was the headphones record updated?",
                                             "fault": "carrier_timeout"}).json()
    assert reply["outcome"] == "unresolved" and reply["tools"][0]["error"] == "carrier_timeout"
    assert "couldn’t refresh" in reply["answer"] and "December 11, 2026" in reply["answer"]


def test_kokoro_gets_full_months_and_spoken_order_digits():
    phrases = list(speech.phrases("ETA Dec 14. Scan Sept. 2. Order 20531."))
    assert phrases == ["ETA December 14.", "Scan September 2.", "Order 2 0 5 3 1."]


def test_voice_can_speak_an_update_for_the_order_from_chat(browser, monkeypatch):
    answers = iter([decision("tracking", "20531"), gemini.Reply(
        "", ("get_carrier_update_time", {"order_id": "previous"}), 1)])
    def generate(_instructions, packet, _max_tokens, tools=()):
        if tools:
            return next(answers)
        if packet["request"] == "carrier_update_time":
            assert "your headphones was December 11, 2026" in packet["verified_result"]
            return gemini.Reply("The carrier checked in on December 11, 2026 at 6:20 p.m. India Standard Time.", None, 1)
        return gemini.Reply("", None, 1)

    monkeypatch.setattr(chat_models, "generate", generate)

    async def transcribe(_pcm):
        return "When was this updated?"

    phrases = []

    def render(phrase):
        phrases.append(phrase)
        return b"\0\0" * 480

    monkeypatch.setattr(groq_voice, "transcribe", transcribe)
    monkeypatch.setattr(speech, "render", render)
    sid = session(browser)
    say(browser, sid, "Track my headphones")
    with browser.websocket_connect(f"/ws/voice/{sid}") as call:
        assert call.receive_json()["type"] == "ready"
        call.send_json({"type": "start"})
        assert call.receive_json()["type"] == "listening"
        for _ in range(8):
            call.send_bytes(b"\x01\x00" * 480)
        call.send_json({"type": "commit"})
        assert call.receive_json()["type"] == "transcribing"
        assert call.receive_json()["text"] == "When was this updated?"
        assert call.receive_json()["text"].startswith("The carrier checked in on December 11, 2026")
        while (event := call.receive()).get("bytes"):
            pass
        assert "reply_done" in event["text"]
        call.send_json({"type": "end"})
        assert call.receive_json()["type"] == "ended"
    assert "The carrier checked in on December 11, 2026" in " ".join(phrases)


def test_live_refund_reply_uses_the_receipt_after_it_is_committed(browser, monkeypatch):
    def generate(_instructions, packet, _max_tokens, tools=()):
        if tools:
            return (decision("return", "30641") if packet["caller"] == "Can I return my kitchen appliance?" else
                    gemini.Reply("", ("support_request", {"action": "refund_destination", "order_id": "30641",
                                                        "destination": "wallet"}), 1))
        if packet["outcome"] == "refund_queued":
            with store.connect() as db:
                row = db.execute("SELECT id, destination FROM refunds").fetchone()
            assert row["id"] == packet["reference"] and row["destination"] == "wallet"
            return gemini.Reply(f"Your simulated store wallet refund is queued. Keep {row['id']} as your reference.", None, 1)
        return gemini.Reply("Would you prefer the refund in your wallet or back to the original payment method?", None, 1)

    monkeypatch.setattr(chat_models, "generate", generate)
    sid = session(browser, "meera")
    offer = say(browser, sid, "Can I return my kitchen appliance?")
    assert offer["answer"].startswith("Would you prefer") and offer["refund_offer"]
    refund = say(browser, sid, "My store wallet, please.")
    assert refund["answer"].startswith("Your simulated store wallet refund is queued.")
    assert refund["refund"]["id"] in refund["answer"]
