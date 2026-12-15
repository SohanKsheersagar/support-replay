import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
import uuid
from fastapi import Cookie, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from app import cases, commerce, hosted, limits, providers, release_routes, reviewer, speech, store, support, voice
from app.access import require_session

@asynccontextmanager
async def lifespan(_app):
    if (providers.voice_enabled() or providers.voice_fixtures()) and not speech.uses_browser():
        try:
            await asyncio.wait_for(asyncio.to_thread(speech.warm), 20)
        except Exception:
            # Calls still return text if the local synthesizer is unavailable.
            pass
    yield


app = FastAPI(title="Support Replay", description="Synthetic support outcome verification demo", lifespan=lifespan)
ROOT = Path(__file__).resolve().parent
store.initialize()
app.include_router(reviewer.router)
app.include_router(release_routes.router)
app.include_router(voice.router)
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")


class SessionRequest(BaseModel):
    customer_id: str


class SessionReference(BaseModel):
    session_id: str


class ActionRequest(SessionReference):
    order_id: str


@app.get("/")
def home():
    return FileResponse(ROOT / "static" / "index.html")


@app.get("/console")
def console():
    return FileResponse(ROOT / "static" / "console.html")


@app.get("/api/customers")
def get_customers():
    return store.customers()


@app.post("/api/sessions")
def new_session(body: SessionRequest, response: Response, request: Request, demo_workspace: str | None = Cookie(default=None)):
    try:
        workspace_id = demo_workspace or str(uuid.uuid4())
        session_id = store.create_session(body.customer_id, workspace_id)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc
    response.set_cookie("demo_workspace", workspace_id, httponly=True, samesite="lax", secure=request.url.scheme == "https")
    mode = (f"Hosted chat · {hosted.provider()}/{providers.reasoning_model()}" if providers.live_enabled()
            else "Guided support · deterministic fixtures")
    return {"session_id": session_id, "customer_id": body.customer_id,
            "skill_version": cases.identity(session_id)["skill_version"],
            "voice_available": providers.voice_enabled(), "voice_fixtures": providers.voice_fixtures(), "mode": mode}


@app.get("/api/orders")
def get_orders(session_id: str, demo_workspace: str | None = Cookie(default=None)):
    require_session(session_id, demo_workspace)
    return [{**order, "details": commerce.details(order)} for order in store.orders_for(session_id)]


@app.get("/api/history")
def get_history(session_id: str, demo_workspace: str | None = Cookie(default=None)):
    require_session(session_id, demo_workspace)
    return store.history(session_id)


@app.post("/api/tracking")
def check_tracking(request: ActionRequest, demo_workspace: str | None = Cookie(default=None)):
    require_session(request.session_id, demo_workspace)
    try:
        return support.tracking(request.session_id, request.order_id)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc


@app.post("/api/missing-delivery")
def report_missing(request: ActionRequest, demo_workspace: str | None = Cookie(default=None)):
    session = require_session(request.session_id, demo_workspace)
    limits.require("turn", session["workspace_id"], 40)
    try:
        return support.missing_delivery(request.session_id, request.order_id)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc


@app.post("/api/reset")
def reset_demo(request: SessionReference, demo_workspace: str | None = Cookie(default=None)):
    require_session(request.session_id, demo_workspace)
    try:
        store.reset_workspace(request.session_id)
        return {"ok": True}
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc
