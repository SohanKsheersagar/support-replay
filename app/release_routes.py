from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Cookie, HTTPException
from pydantic import BaseModel

from app import improvement, limits, providers
from app.access import require_session

router = APIRouter(prefix="/api")


class AnalysisRequest(BaseModel):
    session_id: str
    fixture: Literal["overbroad", "unavailable"] | None = None


class CandidateRequest(BaseModel):
    session_id: str
    candidate_id: str
    fail_replay: bool = False


@router.post("/analysis")
def analyze(body: AnalysisRequest, tasks: BackgroundTasks, demo_workspace: str | None = Cookie(default=None)):
    session = require_session(body.session_id, demo_workspace)
    if body.fixture == "unavailable":
        return {"status": "failed", "error": "Demo fixture: analysis unavailable. Retry from this session."}
    if providers.live_enabled() and not body.fixture:
        limits.require("hosted_drafts", "deployment", 12, seconds=3600)
    result = improvement.propose(session, body.fixture)
    candidate = result["candidate"]
    if candidate and candidate["status"] == "drafting":
        tasks.add_task(improvement.generate, session["workspace_id"], candidate["id"])
    return {"status": "finished", **result}


@router.get("/candidates")
def candidates(session_id: str, demo_workspace: str | None = Cookie(default=None)):
    return improvement.list_candidates(require_session(session_id, demo_workspace))


@router.post("/replay", status_code=202)
def compare(body: CandidateRequest, tasks: BackgroundTasks, demo_workspace: str | None = Cookie(default=None)):
    session = require_session(body.session_id, demo_workspace)
    if providers.live_enabled() and not body.fail_replay:
        limits.require("hosted_replays", "deployment", 6, seconds=3600)
    try:
        candidate = improvement.queue(session["workspace_id"], body.candidate_id)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    tasks.add_task(improvement.compare, session["workspace_id"], body.candidate_id, body.fail_replay)
    return candidate


@router.post("/approve")
def approve(body: CandidateRequest, demo_workspace: str | None = Cookie(default=None)):
    session = require_session(body.session_id, demo_workspace)
    try:
        return {"active": improvement.approve(session["workspace_id"], body.candidate_id)}
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/rollback")
def rollback(body: AnalysisRequest, demo_workspace: str | None = Cookie(default=None)):
    session = require_session(body.session_id, demo_workspace)
    return {"active": improvement.rollback(session["workspace_id"])}
