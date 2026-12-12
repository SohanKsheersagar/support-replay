from fastapi import HTTPException

from app import cases


def require_session(session_id, workspace_id):
    try:
        session = cases.identity(session_id)
    except ValueError:
        session = None
    if not session or not workspace_id or session["workspace_id"] != workspace_id:
        raise HTTPException(404, "Demo session not found. Select a customer to start again.")
    return session
