"""Shared guided, chat, voice and replay turn handler."""

from time import perf_counter

from app import cases, commerce, intent, store, store_policy, support

FAULTS = ("carrier_timeout", "ticket_write", "ticket_response_lost", "reasoning_unavailable")
RETURN_ACTIONS = {"refund", "refund_info", "return", "return_condition", "refund_destination"}
SCOPE = "I can help with order tracking, missing deliveries, and refund review."
DIRECT_ANSWERS = {
    "detail_unavailable": "That detail isn’t available in the demo order records. " + SCOPE,
    "identity": "I’m the Support Replay order support assistant. " + SCOPE,
    "out_of_scope": SCOPE,
    "order_unavailable": "I can’t find that order in the selected demo account.",
}


def run(session_id, text, channel, *, action=None, order_id=None, fault=None, timestamp=None,
        actor="guided", playbook_policy=None, interpret=True, provider_failure=None,
        conversational_reply=None, destination=None, condition=None, topic="overview", compose_reply=None,
        on_answer=None, trace=None):
    tool_started = perf_counter()
    session = cases.identity(session_id)
    timestamp = timestamp or cases.now()
    last_reply = cases.last_reply(session_id) if action in {None, "repeat", "refund_destination", "list_orders", "tracking"} else {}
    if interpret and not action and fault != "reasoning_unavailable":
        action, order_id = intent.route(text, store.orders_for(session_id), order_id, cases.last_case(session).get("issue"),
                                        last_reply.get("pending_order_action"))
    case_followup = action == "case_followup"
    if case_followup:
        action = "missing_delivery"
    if action == "refund_destination":
        offer = last_reply.get("refund_offer") or last_reply.get("refund") or {}
        offered_order = offer.get("order_id")
        mentioned = intent.order_numbers(intent.latest_request(text))
        matches = (not order_id or order_id == offered_order) and (not mentioned or mentioned == {offered_order})
        order_id = offered_order if matches else None
    order = store.order_for(session_id, order_id) if order_id else None
    refund_for_missing = bool(order and action in RETURN_ACTIONS and support.open_missing_review(session, order_id))
    if refund_for_missing:
        action = "missing_delivery"
        case_followup = True
    missed_handoff = False
    if order and order["status"] == "delivered":
        missed_handoff = playbook_policy == "delivered_status_only" and action == "missing_delivery" and not case_followup
        if playbook_policy == "any_delivered_order" and action == "tracking":
            action = "missing_delivery"
    issue = ("refund" if action in {"return", "return_condition", "refund_destination"} else
             "tracking" if action in {"carrier_update_time", "delivery_delay"} else
             action if action in intent.TOOL_ACTIONS else None)
    case_id = cases.contact(session, issue, order_id if order else None, channel, text, timestamp)
    result = {"outcome": "unresolved", "tools": []}
    replacement = cases.replacement_evidence(session, case_id) if case_id and action == "missing_delivery" else None
    if fault == "reasoning_unavailable":
        result.update(answer="Live support is having trouble responding. Please try again in a moment.",
                      failure="reasoning_unavailable", provider_failure=provider_failure)
        recent_id = support.last_discussed_order(session_id) if not order else None
        offer_missing_review(result, order or (store.order_for(session_id, recent_id) if recent_id else None))
    elif action == "order_help_unverified":
        result.update(answer="I couldn’t verify the next step for this order. Could you clarify what you need?",
                      failure="unverified_order_reply")
        offer_missing_review(result, order)
    elif action == "repeat":
        recap = support.recap(last_reply, timestamp)
        result.update(answer=recap or "I haven’t shared a reply yet. " + SCOPE,
                      recap=recap, pending_order_action=last_reply.get("pending_order_action"))
        for key in ("refund_offer", "refund", "condition_prompt", "policy_id"):
            if last_reply.get(key):
                result[key] = last_reply[key]
    elif action == "refund_destination" and not order:
        result.update(answer="Ask for a return for the selected order first, then choose where the demo refund goes.")
    elif action == "conversation":
        result.update(answer=conversational_reply, conversation_only=True)
    elif action == "policy":
        rule = store_policy.answer(topic)
        result.update(answer=rule, outcome="resolved", tools=[{"name": "get_store_policy", "arguments": {"topic": topic},
                                                               "result": {"rule": rule}, "error": None}])
    elif action == "list_orders":
        orders, answer = support.list_orders(session_id)
        result.update(answer=answer, outcome="resolved", orders=orders,
                      pending_order_action=last_reply.get("pending_order_action"),
                      tools=[{"name": "list_orders", "arguments": {}, "result": orders, "error": None}])
    elif action in DIRECT_ANSWERS:
        result.update(answer=DIRECT_ANSWERS[action])
        if action == "order_unavailable":
            result["failure"] = action
    elif not order_id:
        result.update(answer="Which order do you mean? Tell me the item or the order number.", pending_order_action=action)
    elif not order:
        result.update(answer="I can’t find that order in the selected demo account.", failure="order_unavailable")
    elif action in {"price", "payment", "order_details"}:
        result.update(commerce.describe(session, order, action, timestamp))
    elif action == "refund_info":
        result.update(commerce.refund_information(session, order, timestamp), order=order)
    elif action in {"return", "return_condition"} or (action == "refund" and order["status"] == "delivered"):
        result.update(commerce.return_offer(session, order, timestamp, condition=condition, channel=channel))
    elif action == "refund_destination":
        try:
            result.update(commerce.register_refund(session, order, destination or intent.refund_destination(text), timestamp))
        except store.DATABASE_ERRORS:
            result.update(answer="I couldn’t confirm the demo refund. Ask about the same order before trying again.",
                          failure="refund_unconfirmed")
    elif not action:
        result.update(answer="Would you like tracking, help with a missing parcel, or refund review?")
    elif action == "carrier_update_time" and fault == "carrier_timeout":
        answer, _ = support.latest_update(order)
        result.update(answer=f"I couldn’t refresh the carrier record. {answer}", order=order,
                      failure=fault, tools=[tool("get_order_status", order_id, error=fault)])
    elif action in {"tracking", "delivery_delay"} and fault == "carrier_timeout":
        result.update(answer=f"I can’t confirm the current status or ETA for your {order['item']}. "
                             f"The last verified scan was {order['last_event']} at {order['updated_at']}. "
                             "You can retry the status check or report a missing delivery.",
                      failure="carrier_timeout", tools=[tool("get_order_status", order_id, error="carrier_timeout")])
    elif replacement:
        result.update(
            answer=f"A replacement was dispatched. Your dispatch reference is {replacement['reference']}.",
            outcome="resolved", replacement=replacement,
        )
    elif case_followup and not store.committed_ticket(session, order_id, action,
                                                     support.operation_key(session_id, order_id, action)):
        result.update(answer="I couldn’t find an open handoff for that order. Can you tell me what happened?")
    elif missed_handoff:
        checked = support.tracking(session_id, order_id, as_of=timestamp)
        result.update(answer=checked["answer"], failure="missed_handoff", tools=[tool("get_order_status", order_id, result=order)])
    elif action in {"tracking", "carrier_update_time", "delivery_delay"}:
        last_order = last_reply.get("order") or {}
        followup = last_order.get("id") == order_id and last_order.get("updated_at") == order["updated_at"]
        result.update(support.tracking(session_id, order_id, update_time_only=action == "carrier_update_time",
                                       delay_question=action == "delivery_delay", as_of=timestamp))
        result["tools"] = [tool("get_order_status", order_id, result=order)]
        if action == "tracking" and followup and result["carrier_facts"]["overdue"]:
            facts = result["carrier_facts"]["facts"]
            result["answer"] = f"{facts['cause']} {facts['estimate']}"
    else:
        result.update(handoff(session, order, action, fault))
        if refund_for_missing and result.get("ticket"):
            result["answer"] += " There’s nothing to return for a missing parcel. The team can review your refund request on this case."
    if action in RETURN_ACTIONS | {"policy", "order_details"} or refund_for_missing:
        result.update(policy_id=store_policy.HANDBOOK["id"], recap=result["answer"])
    tool_finished = perf_counter()
    if trace is not None:
        trace.update(tool_started=tool_started, tool_finished=tool_finished)
    if compose_reply and not result.get("policy_id") and action not in {"conversation", "order_help_unverified"} and fault != "reasoning_unavailable":
        result["answer"] = compose_reply(text, result, action)
    result.update(case_id=case_id, channel=channel, issue=issue, actor=actor)
    if on_answer:
        on_answer(result["answer"], complete=True)
    cases.reply(session, case_id, channel, result, timestamp)
    return result


def offer_missing_review(result, order):
    if order and order["status"] == "delivered":
        result["review_order_id"] = order["id"]
        result["answer"] += " If the parcel is missing, choose Report missing delivery to send it for human review."


def tool(name, order_id, *, result=None, error=None, issue=None):
    arguments = {"order_id": order_id}
    if issue:
        arguments["issue_type"] = issue
    return {"name": name, "arguments": arguments, "result": result, "error": error}


def handoff(session, order, action, fault):
    order_id = order["id"]
    lookup = tool("get_order_status", order_id, result=order)
    if fault == "carrier_timeout":
        lookup = tool("get_order_status", order_id, error="carrier_timeout")
    if fault == "ticket_write":
        return {"answer": "Support hasn’t received a ticket yet. Please retry this action.",
                "failure": "ticket_write", "tools": [lookup, tool("create_support_ticket", order_id,
                                                                  issue=action, error="ticket_write")]}
    try:
        result = support.handoff(session["id"], order_id, action)
        if fault == "ticket_response_lost":
            raise TimeoutError("Demo ticket confirmation lost")
    except (*store.DATABASE_ERRORS, TimeoutError):
        key = support.operation_key(session["id"], order_id, action)
        try:
            committed = store.committed_ticket(session, order_id, action, key)
        except store.DATABASE_ERRORS:
            committed = None
        if not committed:
            return {"answer": "I can’t confirm that support received the ticket. Try again to check.",
                    "failure": "ticket_uncertain", "tools": [lookup, tool("create_support_ticket", order_id,
                                                                          issue=action, error="write_unconfirmed")]}
        result = {"answer": f"The support team has your request. Your reference is {committed['id']}.",
                  "ticket": dict(committed), "created": False, "outcome": "handed_off",
                  "ticket_recovery": "recovered_persisted_ticket"}
    result["tools"] = [lookup, tool("create_support_ticket", order_id, issue=action, result=result["ticket"])]
    return result
