"""Support case history and evidence, scoped to a demo workspace."""

import json
import uuid
from datetime import datetime, timezone

from app import store

SCHEMA = """
CREATE TABLE IF NOT EXISTS cases(
    id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, customer_id TEXT NOT NULL,
    order_id TEXT NOT NULL REFERENCES orders(id), issue TEXT NOT NULL,
    UNIQUE(workspace_id, customer_id, order_id, issue)
);
CREATE TABLE IF NOT EXISTS case_events(
    id INTEGER PRIMARY KEY, case_id TEXT REFERENCES cases(id),
    session_id TEXT NOT NULL REFERENCES sessions(id), kind TEXT NOT NULL,
    channel TEXT NOT NULL, actor TEXT NOT NULL, timestamp TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS case_events_session_history ON case_events(session_id, id);
CREATE TABLE IF NOT EXISTS conversation_summaries(
    session_id TEXT PRIMARY KEY REFERENCES sessions(id) ON DELETE CASCADE,
    through_event_id BIGINT NOT NULL REFERENCES case_events(id) ON DELETE CASCADE,
    summary TEXT NOT NULL
);
"""


def identity(session_id):
    with store.connect() as db:
        row = db.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
        if not row:
            raise ValueError("Demo session not found")
        return dict(row)


def record(db, session, case_id, kind, channel, actor, detail, timestamp):
    db.execute(
        """INSERT INTO case_events(case_id, session_id, kind, channel, actor, timestamp, detail)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (case_id, session["id"], kind, channel, actor, timestamp, json.dumps(detail)),
    )


def now():
    return datetime.now(timezone.utc).isoformat()


def contact(session, action, order_id, channel, message, timestamp):
    with store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        case_id = None
        if action and order_id:
            db.execute(
                """INSERT INTO cases VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(workspace_id, customer_id, order_id, issue) DO NOTHING""",
                (uuid.uuid4().hex, session["workspace_id"], session["customer_id"], order_id, action),
            )
            case_id = db.execute(
                "SELECT id FROM cases WHERE workspace_id=? AND customer_id=? AND order_id=? AND issue=?",
                (session["workspace_id"], session["customer_id"], order_id, action),
            ).fetchone()["id"]
            previous = db.execute(
                """SELECT timestamp, session_id, channel FROM case_events WHERE case_id = ? AND kind = 'customer'
                   ORDER BY id DESC LIMIT 1""",
                (case_id,),
            ).fetchone()
            if previous:
                seconds = (datetime.fromisoformat(timestamp) - datetime.fromisoformat(previous["timestamp"])).total_seconds()
                if 0 <= seconds <= 7 * 86400 and (previous["session_id"], previous["channel"]) != (session["id"], channel):
                    record(db, session, case_id, "repeat_contact", channel, "customer",
                           {"previous_channel": previous["channel"], "seconds": seconds}, timestamp)
        record(db, session, case_id, "customer", channel, "customer", {"text": message}, timestamp)
        return case_id


def reply(session, case_id, channel, result, timestamp):
    with store.connect() as db:
        record(db, session, case_id, "reply", channel, result.get("actor", "guided"), result, timestamp)


def last_reply(session_id):
    with store.connect() as db:
        row = db.execute(
            """SELECT detail FROM case_events WHERE session_id=? AND kind='reply'
               AND json_extract(detail, '$.conversation_only') IS NULL
               ORDER BY id DESC LIMIT 1""",
            (session_id,),
        ).fetchone()
    return json.loads(row["detail"]) if row else {}


def back_office(session, case_id, timestamp=None):
    latest = "t.created_at DESC, t.id" if store.database_url() else "t.rowid"
    with store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            f"""SELECT c.order_id, t.id ticket_id, t.status FROM cases c
               JOIN tickets t ON t.workspace_id = c.workspace_id AND t.customer_id = c.customer_id
                 AND t.order_id = c.order_id AND t.issue_type = c.issue
               WHERE c.id = ? AND c.workspace_id = ? AND c.customer_id = ? AND c.issue = 'missing_delivery'
               ORDER BY {latest} DESC LIMIT 1""",
            (case_id, session["workspace_id"], session["customer_id"]),
        ).fetchone()
        if not row:
            raise ValueError("No persisted missing delivery handoff was found for this case")
        if row["status"] == "open":
            db.execute("UPDATE tickets SET status = 'completed' WHERE id = ?", (row["ticket_id"],))
            record(db, session, case_id, "replacement_dispatched", "back_office", "human",
                   {"ticket_id": row["ticket_id"], "order_id": row["order_id"],
                    "reference": f"REPL-{row['ticket_id']}", "text": "Replacement dispatch confirmed."},
                   timestamp or now())
        return {"case_id": case_id, "ticket_id": row["ticket_id"], "outcome": "resolved"}


def replacement_evidence(session, case_id):
    with store.connect() as db:
        event = db.execute(
            """SELECT e.detail FROM case_events e JOIN cases c ON c.id = e.case_id
               WHERE c.id = ? AND c.workspace_id = ? AND c.customer_id = ? AND e.kind = 'replacement_dispatched'
               ORDER BY e.id DESC LIMIT 1""",
            (case_id, session["workspace_id"], session["customer_id"]),
        ).fetchone()
    return json.loads(event["detail"]) if event else None


def evidence(session):
    with store.connect() as db:
        rows = db.execute(
            """SELECT e.*, s.skill_version FROM case_events e JOIN sessions s ON s.id = e.session_id
               WHERE e.session_id = ? OR e.case_id IN (SELECT case_id FROM case_events WHERE session_id = ?)
               ORDER BY e.id""",
            (session["id"], session["id"]),
        ).fetchall()
    return [{**dict(row), "detail": json.loads(row["detail"])} for row in rows]


def outcome_history(events):
    results = {}
    for event in events:
        case_id = event["case_id"]
        if not case_id:
            continue
        summary = results.setdefault(case_id, {"outcome": "unresolved", "actor": None,
                                                "evidence_id": None, "repeat_contacts": 0,
                                                "unsupported_claims": 0, "replacement_available": False})
        detail = event["detail"]
        if event["kind"] == "repeat_contact":
            summary["repeat_contacts"] += 1
        elif event["kind"] == "replacement_dispatched":
            summary.update(outcome="resolved", actor="human-assisted", evidence_id=event["id"],
                           replacement_available=False)
        elif event["kind"] == "reply" and detail.get("unsupported_claim"):
            summary["unsupported_claims"] += 1
        elif event["kind"] == "reply" and summary["actor"] != "human-assisted":
            if detail.get("ticket"):
                summary.update(outcome="handed_off", actor=event["actor"], evidence_id=event["id"],
                               replacement_available=detail.get("issue") == "missing_delivery")
            elif detail.get("refund"):
                summary.update(outcome="refund_queued", actor=event["actor"], evidence_id=event["id"])
            elif detail.get("outcome") == "resolved" and detail.get("order"):
                summary.update(outcome="resolved", actor=event["actor"], evidence_id=event["id"])
    return results


def review(session):
    events = evidence(session)
    outcomes = outcome_history(events)
    summaries = list(outcomes.values())
    return {"events": events, "outcomes": outcomes, "metrics": {
        "verified_ai_resolutions": sum(row["outcome"] == "resolved" and row["actor"] == "ai" for row in summaries),
        "verified_guided_resolutions": sum(row["outcome"] == "resolved" and row["actor"] == "guided" for row in summaries),
        "verified_human_assisted_resolutions": sum(row["actor"] == "human-assisted" for row in summaries),
        "demo_refunds_queued": sum(row["outcome"] == "refund_queued" for row in summaries),
        "open_handoffs": sum(row["outcome"] == "handed_off" for row in summaries),
        "repeat_contacts": sum(row["repeat_contacts"] for row in summaries),
        "unsupported_resolution_claims": sum(row["unsupported_claims"] for row in summaries),
    }}


def last_case(session):
    with store.connect() as db:
        row = db.execute(
            """SELECT c.id AS case_id, c.issue, c.order_id FROM cases c JOIN case_events e ON e.case_id = c.id
               WHERE c.workspace_id = ? AND c.customer_id = ? AND e.kind = 'customer'
               ORDER BY e.id DESC LIMIT 1""",
            (session["workspace_id"], session["customer_id"]),
        ).fetchone()
    return dict(row) if row else {}


def workspace_sessions(workspace_id):
    latest = "s.created_at DESC, s.id" if store.database_url() else "s.rowid"
    with store.connect() as db:
        rows = db.execute(
            f"""SELECT s.id, c.name, s.skill_version FROM sessions s JOIN customers c ON c.id = s.customer_id
               WHERE s.workspace_id = ? ORDER BY {latest} DESC LIMIT 30""",
            (workspace_id,),
        )
        return [dict(row) for row in rows]
