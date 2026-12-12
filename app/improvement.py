"""Analyze interaction evidence and gate workspace playbook releases."""

import difflib
import json
import uuid
from functools import partial

from app import cases, playbooks, replay, store, turns


def diagnose(session):
    events = cases.evidence(session)
    customer = None
    evidence = {"reason": "no_failure"}
    for event in events:
        if event["session_id"] != session["id"]:
            continue
        if event["kind"] == "customer":
            customer = event
        if event["kind"] == "reply" and event["detail"].get("failure"):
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
    with store.connect() as db:
        db.execute(
            "INSERT INTO candidates VALUES (?, ?, ?, ?, ?, 'proposed', ?, NULL)",
            (candidate_id, session["workspace_id"], session["id"], session["skill_version"], version,
             json.dumps(evidence)),
        )
    return {"candidate": find(session["workspace_id"], candidate_id), "diagnosis": evidence}


def find(workspace_id, candidate_id):
    with store.connect() as db:
        row = db.execute("SELECT * FROM candidates WHERE workspace_id=? AND id=?", (workspace_id, candidate_id)).fetchone()
    if not row:
        raise ValueError("Candidate not found in this workspace")
    candidate = dict(row)
    candidate["report"] = json.loads(candidate["report"]) if candidate["report"] else None
    candidate["evidence"] = json.loads(candidate["evidence"])
    base, version = candidate["base"], candidate["version"]
    candidate["diff"] = "".join(difflib.unified_diff(playbooks.load(base).splitlines(keepends=True),
                                                       playbooks.load(version).splitlines(keepends=True),
                                                       fromfile=base, tofile=version))
    candidate["expected_change"] = "Route a reported delivery dispute to a person while preserving routine tracking."
    return candidate


def list_candidates(session):
    with store.connect() as db:
        rows = db.execute("SELECT id FROM candidates WHERE session_id=? ORDER BY rowid DESC LIMIT 10",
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
            "UPDATE candidates SET status='pending' WHERE workspace_id=? AND id=? AND status IN ('proposed','failed','rejected','pending')",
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
        baseline = [replay.run(row, partial(turns.run, playbook_policy=playbooks.policy(candidate["base"]))) for row in corpus]
        revision = [replay.run(row, partial(turns.run, playbook_policy=playbooks.policy(candidate["version"]))) for row in corpus]
        target = "dispute-cross-channel"
        fixes_target = any(row["id"] == target and not row["passed"] for row in baseline) and any(
            row["id"] == target and row["passed"] for row in revision
        )
        passed = fixes_target and all(row["passed"] for row in revision)
        report = {"mode": "deterministic fixture", "model": "fixture-parser", "fixes_target": fixes_target,
                  "base_version": candidate["base"], "candidate_version": candidate["version"],
                  "baseline": score(baseline), "revision": score(revision)}
        status = "passed" if passed else "rejected"
    except Exception as exc:
        report, status = {"error": str(exc)}, "failed"
    with store.connect() as db:
        db.execute("UPDATE candidates SET status=?, report=? WHERE id=? AND workspace_id=? AND status='pending'",
                   (status, json.dumps(report), candidate_id, workspace_id))


def approve(workspace_id, candidate_id):
    with store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM candidates WHERE workspace_id=? AND id=? AND status='passed'",
                         (workspace_id, candidate_id)).fetchone()
        if not row or playbooks.active(db, workspace_id) != row["base"]:
            raise ValueError("Approval requires a passing replay against the active playbook")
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
