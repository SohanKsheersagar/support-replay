"""Load the demo's store rules once and apply them to verified order facts."""

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Literal

from app import carrier, cases

HANDBOOK = json.loads((Path(__file__).resolve().parent.parent / "playbooks/store-policy.json").read_text())
WINDOW_DAYS = HANDBOOK["returns"]["days_after_delivery"]
GROUPS = HANDBOOK["returns"]["groups"]
Topic = Literal["overview", "returns", "shipping", "missing_delivery", "refunds", "payment_privacy"]
Condition = Literal["unused", "used", "sealed", "opened"]


def answer(topic: Topic):
    returns = (f"Eligible items may be returned within {WINDOW_DAYS} days of delivery, including the last day. "
               + " ".join(GROUPS[group]["requirement"] for group in ("footwear", "hygiene", "final_sale")))
    policies = {"returns": returns, **{name: HANDBOOK[name] for name in
                ("shipping", "missing_delivery", "refunds", "payment_privacy")}}
    return " ".join(policies.values()) if topic == "overview" else policies[topic]


def return_check(order, group, condition=None, as_of=None):
    rule = GROUPS.get(group)
    if not rule:
        return check("unverified", "I can’t verify a return policy for this item. Support can review it.")
    if group == "final_sale":
        return check("final_sale", f"The {order['item']} was sold as final sale. It’s ineligible for a self-service return.")
    if order["status"] != "delivered":
        return check("in_transit", "A return isn’t available yet because this order hasn’t been marked delivered.")
    delivered = carrier.local_time(order["updated_at"])
    now = carrier.local_time(as_of) if as_of is not None else datetime.now(carrier.INDIA_TIME)
    if delivered is None or now is None or delivered > now:
        return check("unverified", "I can’t verify the delivery date. Support can review it before a return.")
    deadline = delivered.date() + timedelta(days=WINDOW_DAYS)
    if now.date() > deadline:
        return check("expired", f"The {WINDOW_DAYS}-day return window closed on {deadline:%B} {deadline.day}.", deadline)
    required = rule.get("condition")
    if required and (condition == "used" or (required == "sealed" and condition == "opened")):
        return check("condition_denied", "That item is ineligible for a return. " + rule["requirement"], deadline)
    if required and condition not in {required, "sealed"}:
        options = ([{"value": "unused", "label": "Unworn"}, {"value": "used", "label": "Worn"}]
                   if required == "unused" else [{"value": "sealed", "label": "Sealed and unused"},
                                                {"value": "opened", "label": "Opened or used"}])
        return {**check("condition_needed", f"{rule['requirement']} {rule['question']}", deadline), "options": options}
    return check("eligible", None, deadline)


def check(status, reason, deadline=None):
    return {"status": status, "reason": reason, "deadline": deadline.isoformat() if deadline else None}


def reported_condition(db, session, order_id):
    row = db.execute("""SELECT json_extract(e.detail, '$.condition') AS condition
                          FROM case_events e JOIN sessions s ON s.id=e.session_id
                         WHERE s.workspace_id=? AND s.customer_id=? AND e.kind='return_condition'
                           AND json_extract(e.detail, '$.order_id')=? ORDER BY e.id DESC LIMIT 1""",
                     (session["workspace_id"], session["customer_id"], order_id)).fetchone()
    return row["condition"] if row else None


def record_condition(db, session, order_id, condition, channel, timestamp):
    cases.record(db, session, None, "return_condition", channel, "customer",
                 {"order_id": order_id, "condition": condition}, timestamp)
