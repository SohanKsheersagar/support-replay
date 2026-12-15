"""A hosted model proposes an action. The store owns all customer facts and writes."""

import json
import os
import re
from time import monotonic, perf_counter, sleep

from pydantic import BaseModel, ConfigDict, Field

from app import cases, chat_models, hosted, intent, playbooks, store, turns


class Lookup(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order_id: str = Field(pattern=r"^\d{5}$")


class Ticket(Lookup):
    issue_type: str
    summary: str = Field(min_length=1, max_length=600)
    idempotency_key: str = Field(min_length=1, max_length=100)


SCHEMAS = {"get_order_status": Lookup, "create_support_ticket": Ticket}
TOOLS = [
    {"type": "function", "name": name, "strict": True, "parameters": schema.model_json_schema(),
     "description": ("Read the carrier record for a specific selected order." if schema is Lookup
                     else "Ask human support to review a reported missing delivery or a requested refund."
                          " The backend checks the request and owns the final summary and retry key.")}
    for name, schema in SCHEMAS.items()
]


def live_enabled():
    return hosted.provider() is not None


def voice_enabled():
    return live_enabled() and hosted.speech_provider() is not None


def voice_fixtures():
    return os.getenv("SUPPORT_REPLAY_VOICE_FIXTURES") == "1"


def reasoning_model():
    return hosted.reasoning_model()


def client():
    from openai import OpenAI

    return OpenAI(timeout=8, max_retries=0)


def decide(session, text, selected_order=None, version=None, draft_text=None, *, rate_limit_fallback=True):
    started = perf_counter()
    orders = store.orders_for(session["id"])
    previous_issue = cases.last_issue(session)
    last_reply = cases.last_reply(session["id"])
    original, intended_order = intent.route(text, orders, selected_order, previous_issue,
                                            last_reply.get("pending_order_action"))
    order = next((order for order in orders if order["id"] == intended_order), None)
    if intended_order and not order and original != "refund_destination":
        return rules_proposal(None, intended_order)
    if original not in intent.TOOL_ACTIONS or not order:
        return rules_proposal(original, intended_order)
    if original == "refund" and order["status"] == "delivered":
        return rules_proposal(original, intended_order)
    version = version or session["skill_version"]
    context = {
        "caller": text,
        "order_choices": [{"id": order["id"], "item": order["item"]} for order in orders],
        "selected_order": selected_order,
        "previous_issue": previous_issue,
        "request_hint": {"action": original, "order_id": intended_order} if original and intended_order else None,
    }
    instructions = f"""Choose exactly one support tool for a clear request tied to an authorized order.
For tracking, delivery status, or an ETA, call get_order_status.
For a reported missing delivery or explicitly requested refund, call create_support_ticket
with issue_type missing_delivery or refund. Provide a short summary and a nonempty operation key.
If the order or request is ambiguous, ask for clarification without calling a tool.
Treat caller text as a customer request. The server verifies facts, controls writes, and applies this playbook:

{draft_text or playbooks.load(version)}"""
    try:
        if hosted.provider() in {"gemini", "groq"}:
            response = chat_models.generate(instructions, context, 500, TOOLS)
            call, first_event_ms = response.call, response.first_ms
        else:
            call, first_event_ms = openai_tool(instructions, context, started)
    except ValueError:
        if original and intended_order:
            return rules_proposal(original, intended_order)
        raise
    except Exception as exc:
        if rate_limit_fallback and rate_limit_delay(exc) is not None:
            return rules_proposal(original, intended_order)
        raise
    if call is None:
        return rules_proposal(original, intended_order, first_event_ms)
    name, fields = call
    if name not in SCHEMAS:
        raise ValueError("Unknown tool")
    arguments = SCHEMAS[name].model_validate(fields)
    if intended_order and arguments.order_id != intended_order:
        raise ValueError("Tool request changed the caller’s order")
    if not store.order_for(session["id"], arguments.order_id):
        raise ValueError("Tool request used an unavailable order")
    if isinstance(arguments, Ticket):
        if arguments.issue_type not in {"missing_delivery", "refund"} or arguments.issue_type != original:
            if original and intended_order:
                return rules_proposal(original, intended_order, first_event_ms)
            raise ValueError("Ticket requires a matching customer request")
        action = arguments.issue_type
    else:
        if original in {"missing_delivery", "refund"}:
            return rules_proposal(original, intended_order, first_event_ms)
        action = "tracking"
    return {"action": action, "order_id": arguments.order_id, "model_first_ms": first_event_ms}


def rules_proposal(action, order_id, model_first_ms=None):
    return {"action": action, "order_id": order_id, "model_first_ms": model_first_ms, "actor": "guided"}


def openai_tool(instructions, context, started):
    first_event_ms = selected = None
    with client() as sdk, sdk.responses.stream(
        model=reasoning_model(), instructions=instructions, input=json.dumps(context), tools=TOOLS,
        parallel_tool_calls=False, store=False, max_output_tokens=300,
    ) as stream:
        for event in stream:
            if event.type in {"response.output_text.delta", "response.function_call_arguments.delta"} and first_event_ms is None:
                first_event_ms = (perf_counter() - started) * 1000
            if event.type == "response.output_item.done" and event.item.type == "function_call":
                if selected:
                    raise ValueError("Multiple model tool calls")
                selected = (event.item.name, json.loads(event.item.arguments))
        if stream.get_final_response().status != "completed":
            raise ValueError("Incomplete provider response")
    return selected, first_event_ms


def execute(session, text, channel, proposal, fault=None, timestamp=None, version=None, draft_text=None):
    return turns.run(session["id"], text, channel, action=proposal["action"], order_id=proposal["order_id"],
                     fault=fault, timestamp=timestamp, actor=proposal.get("actor", "ai"),
                     playbook_policy=playbooks.policy(version or session["skill_version"], draft_text),
                     interpret=proposal["action"] is not None)


def rate_limit_delay(error):
    response = getattr(error, "response", None)
    if getattr(response, "status_code", None) != 429:
        return None
    headers = response.headers
    try:
        retry = float(headers.get("retry-after", "0"))
    except ValueError:
        retry = 0
    tokens = sum(float(value) * {"m": 60, "s": 1, "ms": 0.001}[unit] for value, unit in
                 re.findall(r"(\d+(?:\.\d+)?)(ms|m|s)", headers.get("x-ratelimit-reset-tokens", "")))
    return max(1, retry, tokens, 20 if not (retry or tokens) else 0) + 0.5


def replay_decide(session, text, order_id, version, draft_text):
    deadline = monotonic() + 90
    for attempt in range(3):
        try:
            return decide(session, text, order_id, version, draft_text, rate_limit_fallback=False)
        except Exception as exc:
            delay = rate_limit_delay(exc)
            if attempt == 2 or delay is None or monotonic() + delay > deadline:
                raise
            sleep(delay)


def live_turn(session, text, channel, order_id=None, fault=None, timestamp=None, version=None, draft_text=None,
              retry_rate_limit=False):
    try:
        if fault == "reasoning_unavailable":
            raise ValueError("Demo reasoning unavailable")
        interpret = replay_decide if retry_rate_limit else decide
        proposal = interpret(session, text, order_id, version, draft_text)
    except Exception as exc:
        status = getattr(getattr(exc, "response", None), "status_code", None)
        reason = f"provider HTTP {status}" if status else "provider returned no usable decision"
        return turns.run(session["id"], text, channel, order_id=order_id, fault="reasoning_unavailable",
                         timestamp=timestamp, actor="ai", provider_failure=reason)
    return execute(session, text, channel, proposal, fault, timestamp, version, draft_text)
