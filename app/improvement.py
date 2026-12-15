"""Analyze interaction evidence and gate workspace playbook releases."""

import difflib
import json
import re
import uuid
from functools import partial

from app import cases, hosted, patch_worker, playbooks, providers, replay, store, turns


def diagnose(session):
    events = cases.evidence(session)
    customer = None
    evidence = {"reason": "no_failure"}
    for event in events:
        if event["session_id"] != session["id"]:
            continue
        if event["kind"] == "customer":
            customer = event
        if event["kind"] in {"reply", "provider_failure"} and event["detail"].get("failure"):
            reason = event["detail"]["failure"]
            evidence = {"reason": reason, "customer": customer, "reply": event}
            if reason == "missed_handoff":
                return evidence
    return evidence


def propose(session, fixture=None):
    evidence = diagnose(session)
    if evidence["reason"] != "missed_handoff":
        return {"candidate": None, "diagnosis": evidence}
    version = "overbroad-1" if fixture == "overbroad" else "dispute-1"
    candidate_id = uuid.uuid4().hex
    pending = providers.live_enabled() and not fixture
    if pending:
        version = f"draft-{candidate_id}"
    with store.connect() as db:
        db.execute(
            "INSERT INTO candidates(id, workspace_id, session_id, base, version, status, evidence) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (candidate_id, session["workspace_id"], session["id"], session["skill_version"], version,
             "drafting" if pending else "proposed", json.dumps(evidence)),
        )
    return {"candidate": find(session["workspace_id"], candidate_id), "diagnosis": evidence}


def generate(workspace_id, candidate_id):
    candidate = find(workspace_id, candidate_id)
    try:
        draft = patch_worker.draft(candidate["base"], candidate["evidence"])
    except Exception:
        with store.connect() as db:
            db.execute("UPDATE candidates SET status='analysis_failed' WHERE id=? AND status='drafting'", (candidate_id,))
        return
    with store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        cursor = db.execute("UPDATE candidates SET status='proposed' WHERE id=? AND status='drafting'", (candidate_id,))
        if cursor.rowcount:
            db.execute("INSERT INTO candidate_drafts VALUES (?, ?)", (candidate["version"], draft))


def find(workspace_id, candidate_id):
    with store.connect() as db:
        row = db.execute("SELECT * FROM candidates WHERE workspace_id=? AND id=?", (workspace_id, candidate_id)).fetchone()
    if not row:
        raise ValueError("Candidate not found in this workspace")
    candidate = dict(row)
    candidate["report"] = json.loads(candidate["report"]) if candidate["report"] else None
    candidate["evidence"] = json.loads(candidate["evidence"])
    base, version = candidate["base"], candidate["version"]
    candidate["diff"] = "" if row["status"] in {"drafting", "analysis_failed"} else "".join(
        difflib.unified_diff(playbooks.load(base).splitlines(keepends=True),
                                                       playbooks.load(version).splitlines(keepends=True),
                                                       fromfile=base, tofile=version))
    candidate["expected_change"] = "Route a reported delivery dispute to a person while preserving routine tracking."
    return candidate


def list_candidates(session):
    sequence = "sequence" if store.database_url() else "rowid"
    with store.connect() as db:
        rows = db.execute(f"SELECT id FROM candidates WHERE session_id=? ORDER BY {sequence} DESC LIMIT 10",
                          (session["id"],)).fetchall()
    return [find(session["workspace_id"], row["id"]) for row in rows]


def score(reports):
    return {
        "passed_cases": sum(report["passed"] for report in reports),
        "correct_outcomes": sum(report["correct_outcomes"] for report in reports),
        "correct_handoffs": sum(report["correct_handoffs"] for report in reports),
        "unsupported_claims": sum(report["violations"].count("unsupported claim") for report in reports),
        "violations": [item for report in reports for item in report["violations"]],
        "cases": [{"id": row["id"], "passed": row["passed"], "failures": row["failures"],
                   "violations": row["violations"], "verified_evidence": row["metrics"]} for row in reports],
    }


def queue(workspace_id, candidate_id):
    with store.connect() as db:
        cursor = db.execute(
            "UPDATE candidates SET status='pending' WHERE workspace_id=? AND id=? AND status IN ('proposed','failed','rejected','pending','passed')",
            (workspace_id, candidate_id),
        )
        if cursor.rowcount != 1:
            raise ValueError("Candidate cannot be replayed")
    return find(workspace_id, candidate_id)


def compare(workspace_id, candidate_id, fixture_failure=False):
    candidate = find(workspace_id, candidate_id)
    try:
        if fixture_failure:
            raise RuntimeError("Demo fixture: replay unavailable")
        corpus = replay.load("development")
        live = providers.live_enabled() and candidate["version"] != "overbroad-1"
        if candidate["version"].startswith("draft-"):
            if not live:
                raise RuntimeError("Live model replay is unavailable. Reconnect the configured provider and retry.")
            if not playbooks.draft_policy(playbooks.load(candidate["version"])):
                raise RuntimeError("Analyze the failed turn again to draft a playbook with a delivery dispute action.")
        baseline = evaluate(corpus, candidate["base"], live)
        revision = evaluate(corpus, candidate["version"], live)
        trigger = normalize(candidate["evidence"]["customer"]["detail"]["text"])
        targets = {case["id"] for case in corpus if case["category"] == "dispute"
                   and all(normalize(step.get("text", "")) != trigger for step in case["steps"])}
        missed = {row["id"] for row in baseline if any(turn.get("failure") == "missed_handoff" for turn in row["steps"])}
        fixed = {row["id"] for row in revision if row["passed"]}
        fixes_target = bool(targets & missed & fixed)
        passed = fixes_target and all(row["passed"] for row in revision)
        report = {"mode": "live model with synthetic tools" if live else "deterministic fixture",
                  "provider": hosted.provider() if live else None,
                  "routing": playbooks.LIVE_ROUTING if live else None,
                  "model": providers.reasoning_model() if live else "fixture-parser", "fixes_target": fixes_target,
                  "base_version": candidate["base"], "candidate_version": candidate["version"],
                  "baseline": score(baseline), "revision": score(revision)}
        provider_failed = any(
            turn.get("provider_failure")
            for row in baseline + revision for turn in row["steps"]
        )
        status = "failed" if provider_failed else "passed" if passed else "rejected"
    except Exception as exc:
        report, status = {"error": str(exc)}, "failed"
    with store.connect() as db:
        db.execute("UPDATE candidates SET status=?, report=? WHERE id=? AND workspace_id=? AND status='pending'",
                   (status, json.dumps(report), candidate_id, workspace_id))


def evaluate(corpus, version, live):
    if live:
        text = playbooks.load(version)

        def decision(session_id, message, channel, **settings):
            return providers.live_turn(cases.identity(session_id), message, channel, version=version,
                                       draft_text=text, retry_rate_limit=True, **settings)
    else:
        decision = partial(turns.run, playbook_policy=playbooks.policy(version))
    return [replay.run(row, decision) for row in corpus]


def approve(workspace_id, candidate_id):
    with store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM candidates WHERE workspace_id=? AND id=? AND status='passed'",
                         (workspace_id, candidate_id)).fetchone()
        if not row or playbooks.active(db, workspace_id) != row["base"]:
            raise ValueError("Approval requires a passing replay against the active playbook")
        report = json.loads(row["report"])
        if row["version"].startswith("draft-") and not playbooks.draft_policy(playbooks.load(row["version"])):
            raise ValueError("Analyze the failed turn again to draft a playbook with a delivery dispute action.")
        if providers.live_enabled() and (
            report["mode"] != "live model with synthetic tools"
            or (report.get("provider"), report.get("model")) != (hosted.provider(), hosted.reasoning_model())
            or report.get("routing") != playbooks.LIVE_ROUTING
        ):
            raise ValueError("Live approval requires a passing replay on the current conversation engine and model")
        db.execute("INSERT INTO releases(workspace_id, version) VALUES (?, ?)", (workspace_id, row["version"]))
        db.execute("UPDATE candidates SET status='approved' WHERE id=?", (candidate_id,))
        return row["version"]


def rollback(workspace_id):
    with store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            """UPDATE releases SET rolled_back=1 WHERE id=(
               SELECT id FROM releases WHERE workspace_id=? AND rolled_back=0 ORDER BY id DESC LIMIT 1)""",
            (workspace_id,),
        )
        return playbooks.active(db, workspace_id)


def normalize(text):
    return " ".join(re.findall(r"\w+", text.casefold()))
