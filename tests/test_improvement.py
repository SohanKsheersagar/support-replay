import pytest
from fastapi.testclient import TestClient

from app import chat_models, gemini, replay, store
from app.main import app


@pytest.fixture
def console(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "improvement.db")
    store.initialize()
    with TestClient(app) as client:
        yield client


def start(client):
    return client.post("/api/sessions", json={"customer_id": "meera"}).json()


def dispute(client, session, text="My kitchen appliance never arrived", **kwargs):
    return client.post("/api/turn", json={"session_id": session["session_id"], "text": text,
                                        "use_playbook": True, **kwargs}).json()


def test_replay_approval_pins_existing_sessions_and_supports_rollback(console, monkeypatch):
    initial = start(console)
    selections = {"session_id": initial["session_id"]}
    missed = dispute(console, initial)
    assert missed["failure"] == "missed_handoff" and missed["outcome"] == "unresolved"
    assert missed["tools"][0]["result"]["status"] == "delivered"

    load = replay.load
    splits = []

    def track(split):
        splits.append(split)
        assert split == "development"
        return load(split)

    monkeypatch.setattr(replay, "load", track)
    for fixture, expected in [("overbroad", "rejected"), (None, "passed")]:
        response = console.post("/api/analysis", json={**selections, "fixture": fixture}).json()
        candidate = response["candidate"]
        assert candidate["evidence"]["customer"]["detail"]["text"] == "My kitchen appliance never arrived"
        assert candidate["diff"].startswith("--- baseline-1")
        selected = {**selections, "candidate_id": candidate["id"]}
        assert console.post("/api/approve", json=selected).status_code == 409
        assert console.post("/api/replay", json=selected).status_code == 202
        review = console.get("/api/candidates", params=selections).json()[0]
        assert review["status"] == expected
        approval = console.post("/api/approve", json=selected)
        if fixture:
            assert approval.status_code == 409
            assert "unexpected ticket writes" in review["report"]["revision"]["violations"]
        else:
            assert approval.json()["active"] == "dispute-1"
            assert review["report"]["revision"]["passed_cases"] == 10
    assert splits == ["development", "development"]

    changed = start(console)
    assert changed["skill_version"] == "dispute-1"
    assert dispute(console, changed, "It says delivered but there’s no package for 30641")["ticket"]["id"]
    assert dispute(console, initial)["failure"] == "missed_handoff"
    assert console.post("/api/rollback", json=selections).json()["active"] == "baseline-1"
    assert start(console)["skill_version"] == "baseline-1"
    assert dispute(console, changed)["outcome"] == "handed_off"


def test_outages_preserve_failure_analysis_and_allow_retry(console):
    initial = start(console)
    selections = {"session_id": initial["session_id"]}
    dispute(console, initial, "Track order 30641", fault="carrier_timeout")
    analysis = console.post("/api/analysis", json=selections).json()
    assert analysis["diagnosis"]["reason"] == "carrier_timeout" and not analysis["candidate"]
    dispute(console, initial)
    failure = console.post("/api/analysis", json={**selections, "fixture": "unavailable"}).json()
    assert failure["status"] == "failed"
    candidate = console.post("/api/analysis", json=selections).json()["candidate"]
    payload = {**selections, "candidate_id": candidate["id"]}
    assert console.post("/api/replay", json={**payload, "fail_replay": True}).status_code == 202
    assert console.get("/api/candidates", params=selections).json()[0]["status"] == "failed"
    assert start(console)["skill_version"] == "baseline-1"
    assert console.post("/api/replay", json=payload).status_code == 202
    assert console.get("/api/candidates", params=selections).json()[0]["status"] == "passed"


def test_fixture_approval_is_not_promoted_when_live_key_is_added(console, monkeypatch):
    initial = start(console)
    selections = {"session_id": initial["session_id"]}
    dispute(console, initial)
    candidate = console.post("/api/analysis", json=selections).json()["candidate"]
    payload = {**selections, "candidate_id": candidate["id"]}
    console.post("/api/replay", json=payload)
    assert console.post("/api/approve", json=payload).json()["active"] == "dispute-1"
    fixture_session = start(console)
    assert fixture_session["skill_version"] == "dispute-1"

    monkeypatch.setenv("OPENAI_API_KEY", "fixture-key")
    assert start(console)["skill_version"] == "baseline-1"
    from app import cases, playbooks

    assert not playbooks.live_allowed(cases.identity(fixture_session["session_id"]))


@pytest.mark.parametrize(("action", "expected"), [
    ("tracking", "rejected"), ("handoff", "passed"), ("handoff with provider outage", "failed"),
])
def test_live_replay_requires_a_behavioral_change_and_working_provider(console, monkeypatch, action, expected):
    monkeypatch.setenv("SUPPORT_REPLAY_CHAT_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "fixture-key")

    steps = {step["text"]: step for case in replay.load("development") for step in case["steps"] if "text" in step}

    def reply(instructions, packet, budget, tools=None):
        if tools is None:
            return gemini.Reply(f"Delivery dispute: {action.split()[0]}  \n"
                                "- Keep routine tracking and refund review available. Use carrier facts.", None, 1)
        step = steps.get(packet["caller"], {"issue": "missing_delivery", "order": "30641"})
        issue, order_id = step.get("issue"), step.get("order")
        if "outage" in action and issue == "missing_delivery":
            raise TimeoutError("Synthetic provider outage")
        return gemini.Reply("", ("support_request", {"action": issue or "tracking", "order_id": order_id,
                                                    "destination": None}), 1)

    monkeypatch.setattr(chat_models, "generate", reply)
    initial = start(console)
    assert dispute(console, initial)["failure"] == "missed_handoff"
    context = {"session_id": initial["session_id"]}
    proposed = console.post("/api/analysis", json=context).json()["candidate"]
    selected = {**context, "candidate_id": proposed["id"]}
    assert console.post("/api/replay", json=selected).status_code == 202
    candidate = console.get("/api/candidates", params=context).json()[0]
    assert candidate["status"] == expected
    approval = console.post("/api/approve", json=selected)
    if expected == "passed":
        assert approval.json()["active"] == candidate["version"]
        changed = start(console)
        handoff = console.post("/api/turn", json={"session_id": changed["session_id"],
                                                  "text": "My kitchen appliance never showed up"}).json()
        assert handoff["outcome"] == "handed_off" and handoff["ticket"]["id"]
        assert console.post("/api/reset", json=context).status_code == 200
        assert dispute(console, changed)["failure"] == "missed_handoff"
    else:
        assert approval.status_code == 409
