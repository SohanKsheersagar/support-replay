import json
import os
import sqlite3
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

from app import playbooks, postgres

DB_PATH = Path(os.getenv("SUPPORT_REPLAY_DB", "support_replay.db"))
REPLAY_DB = ContextVar("replay_db", default=None)
FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "seed.json"
DATABASE_ERRORS = (sqlite3.Error,) + postgres.ERRORS


def database_url():
    return None if REPLAY_DB.get() else os.getenv("DATABASE_URL")


@contextmanager
def connect():
    if url := database_url():
        with postgres.connect(url) as db:
            yield db
        return
    db = sqlite3.connect(REPLAY_DB.get() or DB_PATH)
    try:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        with db:
            yield db
    finally:
        db.close()


def initialize(reset=False):
    from app import cases, commerce

    remote = bool(database_url())
    if remote and reset:
        raise ValueError("Full database reset is only supported with local SQLite.")
    with connect() as db:
        if remote:
            db.execute("BEGIN IMMEDIATE")
            db.executescript(postgres.SCHEMA)
        if reset:
            db.execute("DROP TABLE IF EXISTS conversation_summaries")
            db.executescript("DROP TABLE IF EXISTS candidate_drafts; DROP TABLE IF EXISTS candidates; DROP TABLE IF EXISTS releases; DROP TABLE IF EXISTS case_events; DROP TABLE IF EXISTS cases; DROP TABLE IF EXISTS events; DROP TABLE IF EXISTS tickets; DROP TABLE IF EXISTS refunds; DROP TABLE IF EXISTS sessions; DROP TABLE IF EXISTS orders; DROP TABLE IF EXISTS customers;")
        db.executescript("""
            CREATE TABLE IF NOT EXISTS customers(id TEXT PRIMARY KEY, name TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS orders(id TEXT PRIMARY KEY, customer_id TEXT NOT NULL REFERENCES customers(id), item TEXT NOT NULL, status TEXT NOT NULL, last_event TEXT NOT NULL, updated_at TEXT NOT NULL, eta TEXT);
            CREATE TABLE IF NOT EXISTS sessions(id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, customer_id TEXT NOT NULL REFERENCES customers(id), created_at TEXT NOT NULL, skill_version TEXT NOT NULL DEFAULT 'baseline-1');
            CREATE TABLE IF NOT EXISTS tickets(id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, customer_id TEXT NOT NULL REFERENCES customers(id), order_id TEXT NOT NULL REFERENCES orders(id), issue_type TEXT NOT NULL, summary TEXT NOT NULL, idempotency_key TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'open', created_at TEXT NOT NULL, UNIQUE(workspace_id, customer_id, order_id, issue_type, idempotency_key));
            CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, session_id TEXT NOT NULL REFERENCES sessions(id), customer_id TEXT NOT NULL REFERENCES customers(id), order_id TEXT, ticket_id TEXT, event_type TEXT NOT NULL, source TEXT NOT NULL, detail TEXT NOT NULL, created_at TEXT NOT NULL);
        """)
        db.executescript(cases.SCHEMA + playbooks.SCHEMA + commerce.SCHEMA)
        if remote:
            db.execute("ALTER TABLE candidates ADD COLUMN IF NOT EXISTS sequence BIGINT GENERATED ALWAYS AS IDENTITY")
        seed = json.loads(FIXTURES.read_text())
        db.executemany("INSERT INTO customers VALUES (?, ?) ON CONFLICT (id) DO NOTHING",
                       [(c["id"], c["name"]) for c in seed["customers"]])
        fields = ("id", "customer_id", "item", "status", "last_event", "updated_at", "eta")
        db.executemany("INSERT INTO orders VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT (id) DO NOTHING",
                       [tuple(order[key] for key in fields) for order in seed["orders"]])


def customers():
    with connect() as db:
        return [dict(row) for row in db.execute("SELECT id, name FROM customers ORDER BY name")]


def create_session(customer_id, workspace_id):
    from app import cases

    with connect() as db:
        if not db.execute("SELECT 1 FROM customers WHERE id=?", (customer_id,)).fetchone():
            raise ValueError("Unknown demo customer")
        session_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO sessions(id, workspace_id, customer_id, created_at, skill_version) VALUES (?, ?, ?, ?, ?)",
            (session_id, workspace_id, customer_id, cases.now(), playbooks.active(db, workspace_id)),
        )
        return session_id


def session_customer(session_id):
    with connect() as db:
        row = db.execute("SELECT customer_id FROM sessions WHERE id=?", (session_id,)).fetchone()
        return row["customer_id"] if row else None


def session_workspace(session_id):
    with connect() as db:
        row = db.execute("SELECT workspace_id FROM sessions WHERE id=?", (session_id,)).fetchone()
        return row["workspace_id"] if row else None


def orders_for(session_id):
    with connect() as db:
        return [dict(row) for row in db.execute("""SELECT o.* FROM orders o JOIN sessions s ON s.customer_id=o.customer_id WHERE s.id=? ORDER BY o.id""", (session_id,))]


def order_for(session_id, order_id):
    with connect() as db:
        row = db.execute("""SELECT o.* FROM orders o JOIN sessions s ON s.customer_id=o.customer_id WHERE s.id=? AND o.id=?""", (session_id, order_id)).fetchone()
        return dict(row) if row else None


def event(session_id, customer_id, order_id, event_type, source, detail, ticket_id=None):
    with connect() as db:
        insert_event(db, session_id, customer_id, order_id, event_type, source, detail, ticket_id)


def insert_event(db, session_id, customer_id, order_id, event_type, source, detail, ticket_id):
    db.execute(
        """INSERT INTO events(session_id, customer_id, order_id, ticket_id, event_type, source, detail, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)""",
        (session_id, customer_id, order_id, ticket_id, event_type, source, detail),
    )


def create_ticket(session_id, order_id, issue_type, summary, idempotency_key):
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        identity = db.execute(
            """SELECT s.customer_id, s.workspace_id FROM sessions s
               JOIN orders o ON o.customer_id = s.customer_id WHERE s.id = ? AND o.id = ?""",
            (session_id, order_id),
        ).fetchone()
        if not identity:
            raise ValueError("Order is not available to this demo customer")
        customer_id, workspace_id = identity["customer_id"], identity["workspace_id"]
        prior = db.execute(
            """SELECT * FROM tickets WHERE workspace_id = ? AND customer_id = ? AND order_id = ?
               AND issue_type = ? AND (status = 'open' OR idempotency_key = ?) LIMIT 1""",
            (workspace_id, customer_id, order_id, issue_type, idempotency_key),
        ).fetchone()
        if prior:
            insert_event(db, session_id, customer_id, order_id, "repeat_contact", "browser",
                         "Customer followed up on the existing ticket.", prior["id"])
            return dict(prior), False
        ticket_id = "SR-" + uuid.uuid4().hex[:8].upper()
        db.execute(
            "INSERT INTO tickets VALUES (?, ?, ?, ?, ?, ?, ?, 'open', CURRENT_TIMESTAMP)",
            (ticket_id, workspace_id, customer_id, order_id, issue_type, summary, idempotency_key),
        )
        insert_event(db, session_id, customer_id, order_id, "ticket_created", "browser", summary, ticket_id)
        return dict(db.execute("SELECT * FROM tickets WHERE id=?", (ticket_id,)).fetchone()), True


def history(session_id):
    with connect() as db:
        return [dict(row) for row in db.execute("""SELECT e.*, t.status ticket_status FROM events e LEFT JOIN tickets t ON t.id=e.ticket_id WHERE e.session_id=? ORDER BY e.id DESC LIMIT 50""", (session_id,))]


def reset_workspace(session_id):
    workspace_id = session_workspace(session_id)
    if not workspace_id:
        raise ValueError("Demo session not found")
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("DELETE FROM case_events WHERE session_id IN (SELECT id FROM sessions WHERE workspace_id=?)", (workspace_id,))
        db.execute("DELETE FROM cases WHERE workspace_id=?", (workspace_id,))
        db.execute("DELETE FROM events WHERE session_id IN (SELECT id FROM sessions WHERE workspace_id=?)", (workspace_id,))
        db.execute("DELETE FROM tickets WHERE workspace_id=?", (workspace_id,))
        db.execute("DELETE FROM refunds WHERE workspace_id=?", (workspace_id,))
        db.execute("DELETE FROM candidate_drafts WHERE version IN (SELECT version FROM candidates WHERE workspace_id=?)", (workspace_id,))
        db.execute("DELETE FROM candidates WHERE workspace_id=?", (workspace_id,))
        db.execute("DELETE FROM releases WHERE workspace_id=?", (workspace_id,))
        db.execute("UPDATE sessions SET skill_version=? WHERE workspace_id=?", (playbooks.BASELINE, workspace_id))


def committed_ticket(session, order_id, issue, key):
    with connect() as db:
        return db.execute(
            """SELECT id, status, summary FROM tickets WHERE workspace_id = ? AND customer_id = ? AND order_id = ?
               AND issue_type = ? AND (idempotency_key = ? OR status = 'open')""",
            (session["workspace_id"], session["customer_id"], order_id, issue, key),
        ).fetchone()
