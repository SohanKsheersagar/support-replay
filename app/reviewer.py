from typing import Literal

from fastapi import APIRouter, Cookie, HTTPException
from pydantic import BaseModel, Field

from app import cases, playbooks, turns
from app.access import require_session

router = APIRouter(prefix="/api")


class TurnRequest(BaseModel):
    session_id: str
    text: str = Field(min_length=1, max_length=1000)
    order_id: str | None = Field(default=None, max_length=16)
    channel: Literal["guided", "chat"] = "chat"
    action: Literal["tracking", "missing_delivery", "refund"] | None = None
    use_playbook: bool = False
    fault: Literal["carrier_timeout", "ticket_write", "ticket_response_lost", "reasoning_unavailable"] | None = None


class ReplacementRequest(BaseModel):
    session_id: str
    case_id: str


@router.post("/turn")
def turn(body: TurnRequest, demo_workspace: str | None = Cookie(default=None)):
    session = require_session(body.session_id, demo_workspace)
    policy = playbooks.policy(session["skill_version"]) if body.use_playbook and not body.action else None
    return turns.run(body.session_id, body.text, body.channel, action=body.action,
                     order_id=body.order_id, fault=body.fault, playbook_policy=policy)


@router.get("/review")
def review(session_id: str, demo_workspace: str | None = Cookie(default=None)):
    return cases.review(require_session(session_id, demo_workspace))


@router.post("/replacement")
def replacement(body: ReplacementRequest, demo_workspace: str | None = Cookie(default=None)):
    session = require_session(body.session_id, demo_workspace)
    try:
        return cases.back_office(session, body.case_id)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
