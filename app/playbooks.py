from pathlib import Path

from app import hosted

ROOT = Path(__file__).resolve().parent.parent / "playbooks"
BASELINE = "baseline-1"
LIVE_ROUTING = "conversation-v2"
VERSIONS = {
    BASELINE: "delivered_status_only",
    "dispute-1": "reported_dispute",
    "overbroad-1": "any_delivered_order",
}
DRAFT_ACTIONS = {"Delivery dispute: handoff": "reported_dispute",
                 "Delivery dispute: tracking": "delivered_status_only"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS releases(
    workspace_id TEXT NOT NULL, version TEXT NOT NULL, id INTEGER PRIMARY KEY,
    rolled_back INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS candidate_drafts(
    version TEXT PRIMARY KEY, text TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS candidates(
    id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, session_id TEXT NOT NULL REFERENCES sessions(id),
    base TEXT NOT NULL, version TEXT NOT NULL, status TEXT NOT NULL, evidence TEXT NOT NULL,
    report TEXT
);
"""


def load(version):
    if version.startswith("draft-"):
        from app import store

        with store.connect() as db:
            row = db.execute("SELECT text FROM candidate_drafts WHERE version=?", (version,)).fetchone()
        if row:
            return row["text"]
    if version not in VERSIONS:
        raise ValueError("Unknown playbook version")
    return (ROOT / f"{version}.md").read_text()


def draft_policy(text):
    return DRAFT_ACTIONS.get(text.partition("\n")[0].strip())


def policy(version, draft_text=None):
    if version.startswith("draft-"):
        # Drafts released before the directive was added used the handoff rule.
        return draft_policy(draft_text or load(version)) or "reported_dispute"
    return VERSIONS[version]


def active(db, workspace_id):
    row = db.execute(
        """SELECT r.version FROM releases r WHERE r.workspace_id=? AND r.rolled_back=0
           AND (?=0 OR EXISTS(SELECT 1 FROM candidates c WHERE c.workspace_id=r.workspace_id
             AND c.version=r.version AND c.status='approved'
             AND json_extract(c.report, '$.mode')='live model with synthetic tools'
             AND json_extract(c.report, '$.provider')=? AND json_extract(c.report, '$.model')=?
             AND json_extract(c.report, '$.routing')=?))
           ORDER BY r.id DESC LIMIT 1""",
        (workspace_id, int(hosted.provider() is not None), hosted.provider(), hosted.reasoning_model(), LIVE_ROUTING),
    ).fetchone()
    return row["version"] if row else BASELINE


def live_allowed(session):
    if session["skill_version"] == BASELINE:
        return True
    from app import store

    with store.connect() as db:
        approved = db.execute(
            """SELECT 1 FROM candidates WHERE workspace_id=? AND version=? AND status='approved'
               AND json_extract(report, '$.mode')='live model with synthetic tools'
               AND json_extract(report, '$.provider')=? AND json_extract(report, '$.model')=?
               AND json_extract(report, '$.routing')=?""",
            (session["workspace_id"], session["skill_version"], hosted.provider(), hosted.reasoning_model(), LIVE_ROUTING),
        ).fetchone()
    return bool(approved)
