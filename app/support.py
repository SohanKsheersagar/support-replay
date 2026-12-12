from app import store


def tracking(session_id, order_id):
    order = store.order_for(session_id, order_id)
    if not order:
        raise ValueError("I can’t find that order in the selected demo account.")
    if order["eta"]:
        answer = f"Your {order['item']} is {order['status'].replace('_', ' ')}. The confirmed delivery window is {order['eta']}. Latest carrier update: {order['last_event']}."
    else:
        answer = f"Your {order['item']} is {order['status'].replace('_', ' ')}. There is no confirmed delivery estimate yet. Latest carrier update: {order['last_event']}."
    evidence = f"{answer} Carrier record updated at {order['updated_at']}."
    store.event(session_id, store.session_customer(session_id), order_id, "status_checked", "carrier_fixture", evidence)
    return {"answer": answer, "order": order, "outcome": "resolved"}


def missing_delivery(session_id, order_id):
    order = store.order_for(session_id, order_id)
    if not order:
        raise ValueError("I can’t find that order in the selected demo account.")
    ticket, created = store.create_ticket(session_id, order_id, "missing_delivery", f"Customer reports the {order['item']} was not received. Checked carrier record: {order['status'].replace('_', ' ')} ({order['last_event']}). Human queue: investigate delivery and contact customer.", f"{session_id}:{order_id}:missing_delivery")
    visible_ticket = {key: ticket[key] for key in ("id", "status", "summary")}
    return {"answer": f"I’ve sent this to the support team. Your reference is {ticket['id']}. A person will investigate the delivery and follow up.", "ticket": visible_ticket, "created": created, "outcome": "handed_off"}
