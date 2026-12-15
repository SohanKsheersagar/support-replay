from app import carrier, commerce, store

def require_order(session_id, order_id):
    order = store.order_for(session_id, order_id)
    if not order:
        raise ValueError("I can’t find that order in the selected demo account.")
    return order


def latest_update(order):
    local = carrier.local_time(order["updated_at"])
    if local is None:
        return "I don’t have a verified carrier update time for that order.", "unresolved"
    time = f"{local.hour % 12 or 12}:{local.minute:02d} {'a.m.' if local.hour < 12 else 'p.m.'}"
    return (f"The last carrier update for your {order['item']} was {local:%B} {local.day}, "
            f"{local.year}, at {time} India Standard Time."), "resolved"


def tracking(session_id, order_id, *, update_time_only=False, delay_question=False, as_of=None):
    order = require_order(session_id, order_id)
    if update_time_only:
        answer, outcome = latest_update(order)
        result = {"recap": answer}
    else:
        tracking = carrier.facts(order, as_of)
        facts = tracking["facts"]
        if delay_question:
            answer = f"{facts['cause']} {facts['estimate']}"
        else:
            answer = f"{facts['status']} {facts['estimate']} {facts['scan']}"
        outcome = "resolved"
        result = {"carrier_facts": tracking}
    evidence = f"{answer} Carrier record updated at {order['updated_at']}."
    store.event(session_id, store.session_customer(session_id), order_id, "status_checked", "carrier_fixture", evidence)
    return {**result, "answer": answer, "order": order, "outcome": outcome}


def last_discussed_order(session_id):
    with store.connect() as db:
        row = db.execute(
            """SELECT order_id FROM (
                 SELECT COALESCE(json_extract(detail, '$.order.id'), json_extract(detail, '$.order_details.order_id'),
                                 json_extract(detail, '$.refund_offer.order_id'), json_extract(detail, '$.refund.order_id'),
                                 json_extract(detail, '$.replacement.order_id'), c.order_id) AS order_id
                 FROM case_events e LEFT JOIN cases c ON c.id=e.case_id
                 WHERE e.session_id=? AND e.kind='reply' ORDER BY e.id DESC
               ) WHERE order_id IS NOT NULL LIMIT 1""", (session_id,),
        ).fetchone()
    return row["order_id"] if row else None


def list_orders(session_id):
    orders = commerce.recent_orders(store.orders_for(session_id))
    answer = " ".join(f"{row['item'].capitalize()}, order {row['id']}." for row in orders)
    return orders, f"Here are your orders, newest first. {answer}" if orders else "This demo account has no orders."


STATUS_PHRASES = {
    "shipped": "has shipped",
    "out for delivery": "is out for delivery",
    "processing": "is still being prepared",
    "delayed": "is running late",
    "in transit": "is on the way",
    "delivered": "was marked delivered",
}


def recap(previous, as_of=None):
    if previous.get("recap"):
        return previous["recap"]
    if order := previous.get("order"):
        status = STATUS_PHRASES[order["status"]]
        message = f"Of course. I was saying your order {status}."
        tracking = carrier.facts(order, as_of)
        if order.get("eta") and not tracking["current_estimate"]:
            return f"{message} {tracking['facts']['estimate']}"
        if eta := order.get("eta"):
            eta = eta.replace("Dec ", "December ")
            if "–" in eta:
                return f"{message} The delivery window is {eta}."
            return f"{message} It’s expected on {eta}."
        if order["status"] != "delivered":
            return f"{message} The carrier hasn’t confirmed an arrival time yet."
        return message
    if ticket := previous.get("ticket"):
        return f"No problem. The support team has your request. Your reference is {ticket['id']}."
    if answer := previous.get("answer"):
        return "Of course. " + answer
    return None


def operation_key(session_id, order_id, issue):
    return f"{session_id}:{order_id}:{issue}"


def open_missing_review(session, order_id):
    issue = "missing_delivery"
    ticket = store.committed_ticket(session, order_id, issue, operation_key(session["id"], order_id, issue))
    return ticket if ticket and ticket["status"] == "open" else None


def handoff(session_id, order_id, issue):
    order = require_order(session_id, order_id)
    if issue == "missing_delivery":
        report = f"Customer reports the {order['item']} was not received."
        next_step = "Investigate delivery and contact customer."
    elif issue == "refund":
        report = f"Customer requested a refund for the {order['item']}."
        next_step = "Review refund eligibility and contact customer."
    else:
        raise ValueError("Unsupported issue")
    summary = f"{report} Last carrier record: {order['status']} ({order['last_event']}). Human queue: {next_step}"
    ticket, created = store.create_ticket(session_id, order_id, issue, summary,
                                          operation_key(session_id, order_id, issue))
    visible = {key: ticket[key] for key in ("id", "status", "summary")}
    return {"answer": f"The support team has your request. Your reference is {ticket['id']}. "
                      "A person will review it and follow up.",
            "ticket": visible, "created": created, "outcome": "handed_off"}


def missing_delivery(session_id, order_id):
    return handoff(session_id, order_id, "missing_delivery")
