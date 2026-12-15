import os
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import cases, commerce, limits, store, support
from app.main import app


def test_postgres_persists_workspace_and_replays_in_isolation(monkeypatch):
    url = os.getenv("SUPPORT_REPLAY_TEST_POSTGRES_URL")
    if not url:
        pytest.skip("Set SUPPORT_REPLAY_TEST_POSTGRES_URL to a disposable PostgreSQL database")
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("SUPPORT_REPLAY_CHAT_PROVIDER", "off")
    monkeypatch.setenv("SUPPORT_REPLAY_TRANSCRIPTION_PROVIDER", "off")
    monkeypatch.setattr(cases, "now", lambda: "2026-12-16T10:00:00+05:30")
    store.initialize()
    store.initialize()

    scope = f"test-{uuid4().hex}"
    limits.require(scope, "deployment", 1)
    with pytest.raises(HTTPException, match="429"):
        limits.require(scope, "deployment", 1)
    with store.connect() as db:
        db.execute("DELETE FROM request_budgets WHERE scope=?", (scope,))

    with TestClient(app) as browser:
        sid = browser.post("/api/sessions", json={"customer_id": "meera"}).json()["session_id"]
        session = {"session_id": sid}
        identity = cases.identity(sid)
        delivered = {**session, "order_id": "30641"}
        foreign = {**session, "order_id": "20532"}
        assert browser.post("/api/tracking", json=foreign).status_code == 404

        order = store.order_for(sid, "30641")
        with ThreadPoolExecutor(max_workers=2) as threads:
            refunds = list(threads.map(lambda destination: commerce.register_refund(
                identity, order, destination, cases.now())["refund"], ("wallet", "original")))
        assert refunds[0]["id"] == refunds[1]["id"]
        assert sum(refund["created"] for refund in refunds) == 1

        missed = browser.post("/api/turn", json={**session, "text": "My kitchen appliance never arrived",
                                                "use_playbook": True}).json()
        assert missed.get("failure") == "missed_handoff", missed
        assert support.last_discussed_order(sid) == "30641"
        draft = browser.post("/api/analysis", json=session).json()["candidate"]
        candidate = {**session, "candidate_id": draft["id"]}
        assert browser.post("/api/replay", json=candidate).status_code == 202
        review = browser.get("/api/candidates", params=session).json()[0]
        assert review["status"] == "passed"
        assert browser.post("/api/approve", json=candidate).json()["active"] == "dispute-1"

        first = browser.post("/api/missing-delivery", json=delivered).json()["ticket"]["id"]
        with TestClient(app, cookies=browser.cookies) as reopened:
            latest = reopened.post("/api/sessions", json={"customer_id": "meera"}).json()
            assert latest["skill_version"] == "dispute-1"
            second = reopened.post("/api/missing-delivery", json={**delivered,
                                  "session_id": latest["session_id"]}).json()["ticket"]["id"]
            assert second == first
            assert reopened.post("/api/rollback", json=session).json()["active"] == "baseline-1"
        assert browser.post("/api/reset", json=session).status_code == 200
