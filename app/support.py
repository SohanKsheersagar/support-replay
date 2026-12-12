from app import store


def require_order(session_id, order_id):
    order = store.order_for(session_id, order_id)
    if not order:
        raise ValueError("I can’t find that order in the selected demo account.")
    return order


def tracking(session_id, order_id):
    order = require_order(session_id, order_id)
    eta = (f"The confirmed delivery window is {order['eta']}." if order["eta"]
           else "There is no confirmed delivery estimate yet.")
    carrier_event = order["last_event"].rstrip(".")
    answer = f"The carrier lists your {order['item']} as {order['status']}. {eta} Latest carrier update: {carrier_event}."
    evidence = f"{answer} Carrier record updated at {order['updated_at']}."
    store.event(session_id, store.session_customer(session_id), order_id, "status_checked", "carrier_fixture", evidence)
    return {"answer": answer, "order": order, "outcome": "resolved"}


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
