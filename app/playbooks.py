from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "playbooks"
BASELINE = "baseline-1"
VERSIONS = {
    BASELINE: "delivered_status_only",
    "dispute-1": "reported_dispute",
    "overbroad-1": "any_delivered_order",
}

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


def policy(version):
    return "reported_dispute" if version.startswith("draft-") else VERSIONS[version]


def active(db, workspace_id):
    row = db.execute(
        "SELECT version FROM releases WHERE workspace_id=? AND rolled_back=0 ORDER BY id DESC LIMIT 1",
        (workspace_id,),
    ).fetchone()
    return row["version"] if row else BASELINE
