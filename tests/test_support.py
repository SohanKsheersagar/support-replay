import uuid
from concurrent.futures import ThreadPoolExecutor
from fastapi.testclient import TestClient
from app import replay, store, support


def setup_db(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "test.db")
    store.initialize(reset=True)


def test_order_lookup_is_scoped_to_selected_customer(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    session = store.create_session("priya", str(uuid.uuid4()))
    assert store.order_for(session, "20531") is None
    assert len(store.orders_for(session)) == 2


def test_tracking_uses_only_confirmed_eta(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    session = store.create_session("arjun", str(uuid.uuid4()))
    result = support.tracking(session, "20531")
    assert result["outcome"] == "resolved"
    assert "no confirmed delivery estimate" in result["answer"]
    assert "Dec 14" not in result["answer"]


def test_repeat_delivery_report_reuses_open_ticket(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    session = store.create_session("meera", str(uuid.uuid4()))
    first = support.missing_delivery(session, "30641")
    second = support.missing_delivery(session, "30641")
    assert first["created"] is True
    assert second["created"] is False
    assert first["ticket"]["id"] == second["ticket"]["id"]
    assert any(row["event_type"] == "repeat_contact" for row in store.history(session))


def test_foreign_order_write_is_rejected(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    session = store.create_session("priya", str(uuid.uuid4()))
    try:
        store.create_ticket(session, "20531", "missing_delivery", "reported", "retry-1")
    except ValueError:
        pass
    else:
        raise AssertionError("cross-customer ticket write was accepted")


def test_ticket_state_is_isolated_by_workspace(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    first_workspace, second_workspace = str(uuid.uuid4()), str(uuid.uuid4())
    first = store.create_session("meera", first_workspace)
    followup = store.create_session("meera", first_workspace)
    isolated = store.create_session("meera", second_workspace)
    ticket = support.missing_delivery(first, "30641")["ticket"]["id"]
    repeated = support.missing_delivery(followup, "30641")
    separate = support.missing_delivery(isolated, "30641")
    assert repeated["ticket"]["id"] == ticket
    assert separate["ticket"]["id"] != ticket


def test_api_requires_workspace_cookie_and_scopes_order_actions(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    from app.main import app

    with TestClient(app) as client, TestClient(app) as other_client:
        created = client.post("/api/sessions", json={"customer_id": "priya"})
        session_id = created.json()["session_id"]
        assert "demo_workspace" in created.cookies
        assert len(client.get("/api/orders", params={"session_id": session_id}).json()) == 2
        assert other_client.get("/api/orders", params={"session_id": session_id}).status_code == 404
        foreign = client.post("/api/tracking", json={"session_id": session_id, "order_id": "20531"})
        assert foreign.status_code == 404


def test_concurrent_delivery_reports_share_one_ticket(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    workspace = str(uuid.uuid4())
    sessions = [store.create_session("meera", workspace) for _ in range(2)]
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda session: support.missing_delivery(session, "30641"), sessions))
    assert sum(result["created"] for result in results) == 1
    assert results[0]["ticket"]["id"] == results[1]["ticket"]["id"]
    assert sorted(store.history(session)[0]["event_type"] for session in sessions) == [
        "repeat_contact", "ticket_created",
    ]


def test_replay_preserves_demo_tickets(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    session = store.create_session("meera", str(uuid.uuid4()))
    ticket = support.missing_delivery(session, "30641")["ticket"]
    replay.run({
        "id": "tracking", "action": "tracking", "customer_id": "priya", "order_id": "10421",
        "required": "4–7 p.m.", "outcome": "resolved", "event": "status_checked", "has_ticket": False,
    })
    assert store.history(session)[0]["ticket_id"] == ticket["id"]


def test_guided_handoff_history_and_reset_use_browser_workspace(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    from app.main import app

    with TestClient(app) as client, TestClient(app) as other_client:
        assert client.get("/").status_code == 200
        assert client.get("/console").status_code == 200
        session = client.post("/api/sessions", json={"customer_id": "meera"}).json()["session_id"]
        other_session = other_client.post("/api/sessions", json={"customer_id": "meera"}).json()["session_id"]
        action = {"session_id": session, "order_id": "30641"}
        ticket = client.post("/api/missing-delivery", json=action).json()["ticket"]
        repeated = client.post("/api/missing-delivery", json=action).json()
        assert repeated["created"] is False
        assert repeated["ticket"] == ticket
        other_action = {**action, "session_id": other_session}
        other_ticket = other_client.post("/api/missing-delivery", json=other_action).json()["ticket"]
        assert other_ticket["id"] != ticket["id"]
        params = {"session_id": session}
        history = client.get("/api/history", params=params).json()
        assert [event["event_type"] for event in history] == ["repeat_contact", "ticket_created"]
        assert other_client.post("/api/reset", json=params).status_code == 404
        assert client.post("/api/reset", json=params).status_code == 200
        assert client.get("/api/history", params=params).json() == []
        assert other_client.get("/api/history", params={"session_id": other_session}).json()[0]["ticket_id"] == other_ticket["id"]
