from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient
import pytest

from app import cases, commerce, speech, store
from app.main import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "commerce.db")
    monkeypatch.setattr(cases, "now", lambda: "2026-12-15T10:00:00+05:30")
    for key in ("GROQ_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    store.initialize()
    with TestClient(app) as browser:
        yield browser


def session(client, customer="meera"):
    return client.post("/api/sessions", json={"customer_id": customer}).json()["session_id"]


def say(client, sid, text, order_id=None):
    response = client.post("/api/turn", json={"session_id": sid, "text": text, "order_id": order_id})
    response.raise_for_status()
    return response.json()


def test_order_details_are_verified_and_scoped(client, monkeypatch):
    monkeypatch.setattr(cases, "now", lambda: "2026-12-15T10:00:00+05:30")
    sid = session(client, "arjun")
    price = say(client, sid, "How much did I pay for order 20532?")
    assert "₹1,299" in price["answer"] and "card ending in 2053" in price["answer"]
    assert not price["tools"]
    summary = say(client, sid, "Show my order details", "20532")
    assert summary["order_details"]["currency"] == "INR"
    assert summary["order_details"]["quantity"] == 1
    assert "December 11" in summary["answer"]
    assert "Dec 14 delivery estimate has passed" in summary["answer"]
    payment = say(client, sid, "What payment method did I use?", "20532")
    assert "You used card ending in 2053" in payment["answer"] and not payment["tools"]
    for question in ("What is the price of Bitcoin?", "What payment methods does Amazon accept?",
                     "Can I see the invoice?", "What is my full card number?"):
        outside_order_details = say(client, sid, question, "20532")
        assert "order_details" not in outside_order_details and not outside_order_details["tools"]
    foreign = say(client, sid, "What is the price of order 30641?", "20532")
    assert foreign["failure"] == "order_unavailable" and "order_details" not in foreign


@pytest.mark.parametrize(("choice", "destination"), [
    ("Yes, please put it in my wallet", "wallet"),
    ("I’d like the original payment method", "original"),
])
def test_eligible_return_quotes_amount_and_persists_one_simulated_refund(client, choice, destination):
    sid = session(client)
    offer = say(client, sid, "I'd like to return my kitchen appliance")
    assert offer["refund_offer"]["order_id"] == "30641"
    assert "₹5,499" in offer["answer"] and "original payment method" in offer["answer"]
    repeat_offer = say(client, sid, "Could you repeat that?")
    assert repeat_offer["refund_offer"] == offer["refund_offer"]
    with store.connect() as db:
        assert db.execute("SELECT count(*) FROM refunds").fetchone()[0] == 0
    approved = say(client, sid, choice)
    refund = approved["refund"]
    assert refund["destination"] == destination and refund["amount_paise"] == 549900
    assert refund["status"] == "simulated_pending" and refund["created"]
    assert "No real money will move" in approved["answer"]
    other = session(client)
    duplicate = say(client, other, "Can I return order 30641?")
    assert duplicate["refund"]["id"] == refund["id"] and not duplicate["refund"]["created"]
    report = client.get("/api/review", params={"session_id": other}).json()
    assert report["metrics"]["demo_refunds_queued"] == 1


def test_destination_without_the_current_order_offer_does_not_queue_money(client):
    sid = session(client)
    assert "refund" not in say(client, sid, "Store wallet", "30641")
    assert say(client, sid, "I want to return order 30641")["refund_offer"]
    changed = say(client, sid, "Store wallet", "30642")
    assert "refund" not in changed and "Ask for a return" in changed["answer"]
    with store.connect() as db:
        assert db.execute("SELECT count(*) FROM refunds").fetchone()[0] == 0


def test_ineligible_returns_explain_final_sale_transit_expiry_and_dispute(client):
    arjun = session(client, "arjun")
    expired_or_final = say(client, arjun, "I’d like to return the screen protector")
    shipped = say(client, arjun, "I want to return my charger")
    assert "final sale" in expired_or_final["answer"]
    assert "hasn’t been marked delivered" in shipped["answer"]
    assert not shipped.get("refund_offer") and not expired_or_final.get("refund_offer")
    assert say(client, arjun, "I'd like a refund for my charger")["outcome"] == "handed_off"

    meera = session(client)
    with store.connect() as db:
        db.execute("UPDATE orders SET updated_at='2026-11-30T12:00:00+05:30' WHERE id='30641'")
    assert "closed on December 14" in say(client, meera, "Can I return my kitchen appliance?")["answer"]
    review = say(client, meera, "My kitchen appliance never arrived")
    followup = say(client, meera, "Can I return my kitchen appliance?")
    assert followup["ticket"]["id"] == review["ticket"]["id"]
    assert not followup.get("refund_offer")


def test_concurrent_refund_requests_cannot_queue_twice(client):
    sid = session(client)
    identity = cases.identity(sid)
    order = store.order_for(sid, "30641")
    with ThreadPoolExecutor(max_workers=2) as pool:
        records = list(pool.map(lambda choice: commerce.register_refund(identity, order, choice, cases.now()),
                                ["original", "wallet"]))
    refunds = [record["refund"] for record in records]
    assert refunds[0]["id"] == refunds[1]["id"]
    assert refunds[0]["destination"] == refunds[1]["destination"]
    assert sum(refund["created"] for refund in refunds) == 1


def test_voice_turns_say_rupees_without_changing_visual_price():
    assert list(speech.phrases("You paid ₹1,299.")) == ["You paid 1,299 rupees."]
