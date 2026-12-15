"""Fictional order totals, return policy, and workspace refund records."""

import json
import uuid
from datetime import date
from pathlib import Path

from app import carrier, store, store_policy

SEED = json.loads((Path(__file__).resolve().parent.parent / "fixtures/commerce.json").read_text())
DESTINATIONS = {"original", "wallet"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS refunds(
    id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, customer_id TEXT NOT NULL,
    order_id TEXT NOT NULL REFERENCES orders(id), amount_paise INTEGER NOT NULL,
    destination TEXT NOT NULL CHECK(destination IN ('original', 'wallet')),
    created_at TEXT NOT NULL,
    UNIQUE(workspace_id, customer_id, order_id)
);
"""


def amount(paise):
    rupees, change = divmod(paise, 100)
    return f"₹{rupees:,}" + (f".{change:02d}" if change else "")


def spoken_date(value):
    return f"{value.strftime('%B')} {value.day}"


def recent_orders(orders):
    summaries = [{"id": order["id"], "item": order["item"],
                  "placed_on": SEED["orders"].get(order["id"], {}).get("placed_on")} for order in orders]
    return sorted(summaries, key=lambda order: (order["placed_on"] or "", order["id"]), reverse=True)


def details(order, condition=None, as_of=None):
    record = SEED["orders"].get(order["id"])
    if not record:
        return None
    decision = store_policy.return_check(order, record.get("return_group"), condition, as_of)
    return {
        "order_id": order["id"], "item": order["item"], "status": order["status"], "quantity": 1,
        "currency": "INR", "paid_paise": record["paid_paise"], "total": amount(record["paid_paise"]),
        "payment": record["payment"], "placed_on": record["placed_on"], "expected_delivery": order["eta"],
        "return_deadline": decision["deadline"], "return_available": decision["status"] == "eligible",
        "return_reason": decision["reason"], "return_decision": decision,
    }


def describe(session, order, action, as_of=None):
    condition = blocked = None
    if action == "order_details":
        with store.connect() as db:
            condition = store_policy.reported_condition(db, session, order["id"])
            blocked = missing_dispute(db, session, order["id"])
    record = details(order, condition, as_of)
    if not record:
        return {"answer": "I don’t have payment details for that order.", "outcome": "unresolved"}
    paid = f"You paid {record['total']} for your {order['item']} using {record['payment']}."
    if action == "price":
        return {"answer": paid, "outcome": "resolved", "order_details": record}
    if action == "payment":
        return {"answer": f"You used {record['payment']} to pay for your {order['item']}.",
                "outcome": "resolved", "order_details": record}
    placed = spoken_date(date.fromisoformat(record["placed_on"]))
    answer = f"{paid} You placed order {order['id']} on {placed}. The carrier status is {order['status']}."
    if order["eta"]:
        answer += " " + carrier.facts(order, as_of)["facts"]["estimate"]
    if blocked:
        answer += " " + blocked
        record.update(return_available=False, return_reason=blocked,
                      return_decision=store_policy.check("human_review", blocked))
    elif record["return_reason"]:
        answer += " " + record["return_reason"]
    else:
        answer += f" You can request a return through {spoken_date(date.fromisoformat(record['return_deadline']))}."
    return {"answer": answer, "outcome": "resolved", "order_details": record}


def existing(db, session, order_id):
    return db.execute(
        """SELECT id, order_id, amount_paise, destination FROM refunds
           WHERE workspace_id=? AND customer_id=? AND order_id=?""",
        (session["workspace_id"], session["customer_id"], order_id),
    ).fetchone()


def return_offer(session, order, as_of=None, *, condition=None, channel=None):
    with store.connect() as db:
        if condition:
            db.execute("BEGIN IMMEDIATE")
        reported = store_policy.reported_condition(db, session, order["id"])
        record = details(order, reported, as_of)
        if not record:
            return {"answer": "This demo order has no payment information, so I can’t start a refund.", "outcome": "unresolved"}
        prior = existing(db, session, order["id"])
        if prior:
            return refund_reply(prior, record, created=False)
        if blocked := missing_dispute(db, session, order["id"]):
            return {"answer": blocked, "outcome": "unresolved"}
        if condition and record["return_decision"]["status"] in {"eligible", "condition_needed"}:
            store_policy.record_condition(db, session, order["id"], condition, channel, as_of)
            record = details(order, condition, as_of)
    decision = record["return_decision"]
    if record["return_reason"]:
        result = {"answer": record["return_reason"], "outcome": "unresolved", "return_decision": decision}
        if decision["status"] == "condition_needed":
            result["condition_prompt"] = {"order_id": order["id"], "options": decision["options"]}
        return result
    deadline = spoken_date(date.fromisoformat(decision["deadline"]))
    return {
        "answer": f"You can request a return for the {order['item']} through {deadline}. "
                  f"The demo refund would be {record['total']}. "
                  f"Would you like the demo refund back to your original payment method "
                  f"({record['payment']}) or in your store wallet?",
        "outcome": "unresolved", "refund_offer": {"order_id": order["id"], "amount": record["total"]},
        "return_decision": decision,
    }


def refund_information(session, order, as_of=None):
    if order["status"] == "delivered":
        return return_offer(session, order, as_of)
    return {"answer": f"A refund for your {order['item']} would need a review by the support team. "
                      f"To start a review, you can ask me to request a refund for the {order['item']}.",
            "outcome": "resolved"}


def missing_dispute(db, session, order_id):
    row = db.execute(
        """SELECT 1 FROM cases c
           WHERE c.workspace_id=? AND c.customer_id=? AND c.order_id=? AND c.issue='missing_delivery'
             AND EXISTS (SELECT 1 FROM case_events WHERE case_id=c.id AND kind='customer')""",
        (session["workspace_id"], session["customer_id"], order_id),
    ).fetchone()
    return "There’s a missing delivery report for this order. Support needs to review that before a return." if row else None


def register_refund(session, order, destination, as_of=None):
    if destination not in DESTINATIONS:
        raise ValueError("Unknown demo refund destination")
    with store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        latest = db.execute(
            "SELECT * FROM orders WHERE id=? AND customer_id=?",
            (order["id"], session["customer_id"]),
        ).fetchone()
        if not latest:
            raise ValueError("Order is not available to this customer")
        record = details(latest, store_policy.reported_condition(db, session, order["id"]), as_of)
        if not record:
            return {"answer": "This demo order has no payment information, so I can’t start a refund.", "outcome": "unresolved"}
        prior = existing(db, session, order["id"])
        if prior:
            return refund_reply(prior, record, created=False)
        denial = missing_dispute(db, session, order["id"]) or record["return_reason"]
        if denial:
            return {"answer": denial, "outcome": "unresolved"}
        refund_id = "RF-" + uuid.uuid4().hex[:8].upper()
        db.execute("INSERT INTO refunds VALUES (?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)",
                   (refund_id, session["workspace_id"], session["customer_id"], order["id"],
                    record["paid_paise"], destination))
        return refund_reply(existing(db, session, order["id"]), record, created=True)


def refund_reply(row, record, *, created):
    destination = "your store wallet" if row["destination"] == "wallet" else f"your original payment method ({record['payment']})"
    text = "I’ve queued" if created else "I’ve already queued"
    refund = {**dict(row), "status": "simulated_pending", "total": amount(row["amount_paise"]), "created": created}
    return {
        "answer": f"{text} a demo refund of {refund['total']} to {destination}. "
                  f"Your reference is {row['id']}. No real money will move.",
        "outcome": "refund_queued", "refund": refund,
    }
