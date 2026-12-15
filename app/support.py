from datetime import datetime, timedelta, timezone

from app import commerce, store

INDIA_TIME = timezone(timedelta(hours=5, minutes=30))

def require_order(session_id, order_id):
    order = store.order_for(session_id, order_id)
    if not order:
        raise ValueError("I can’t find that order in the selected demo account.")
    return order


def latest_update(order):
    try:
        updated = datetime.fromisoformat(order["updated_at"])
    except (TypeError, ValueError):
        updated = None
    if updated is None or updated.tzinfo is None:
        return "I don’t have a verified carrier update time for that order.", "unresolved"
    local = updated.astimezone(INDIA_TIME)
    time = f"{local.hour % 12 or 12}:{local.minute:02d} {'a.m.' if local.hour < 12 else 'p.m.'}"
    return (f"The last carrier update for your {order['item']} was {local:%B} {local.day}, "
            f"{local.year}, at {time} India Standard Time."), "resolved"


def tracking(session_id, order_id, *, update_time_only=False):
    order = require_order(session_id, order_id)
    if update_time_only:
        answer, outcome = latest_update(order)
    else:
        eta = (f"The confirmed delivery window is {order['eta']}." if order["eta"]
               else "There is no confirmed delivery estimate yet.")
        carrier_event = order["last_event"].rstrip(".")
        answer = f"The carrier lists your {order['item']} as {order['status']}. {eta} Latest carrier update: {carrier_event}."
        outcome = "resolved"
    evidence = f"{answer} Carrier record updated at {order['updated_at']}."
    store.event(session_id, store.session_customer(session_id), order_id, "status_checked", "carrier_fixture", evidence)
    result = {"answer": answer, "order": order, "outcome": outcome}
    if update_time_only:
        result["recap"] = answer
    return result


def last_discussed_order(session_id):
    with store.connect() as db:
        row = db.execute(
            """SELECT order_id FROM (
                 SELECT COALESCE(json_extract(detail, '$.order.id'), json_extract(detail, '$.order_details.order_id'),
                                 json_extract(detail, '$.refund_offer.order_id'), json_extract(detail, '$.refund.order_id'),
                                 json_extract(detail, '$.replacement.order_id')) AS order_id
                 FROM case_events WHERE session_id=? AND kind='reply' ORDER BY id DESC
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


def recap(previous):
    if previous.get("recap"):
        return previous["recap"]
    if order := previous.get("order"):
        status = STATUS_PHRASES[order["status"]]
        message = f"Of course. I was saying your order {status}."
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
