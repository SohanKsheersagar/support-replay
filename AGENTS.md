# Support Replay contributor guide

Follow the Ponytail skill for code changes. Build a runnable slice, add focused test cases, run them, and commit after they pass.

## Setup and commands

- Create an environment and install with `python -m pip install -r requirements.txt`.
- Start the app with `uvicorn app.main:app --reload` and open `http://127.0.0.1:8000`.
- Initialize/reset synthetic fixtures with `python -m app.seed`.
- Run checks with `pytest`.
- Run golden replay with `python -m app.replay`; run one case with `python -m app.replay --case CASE_ID`.

## Structure and data

- `app/static/` contains the customer storefront and reviewer console.
- `app/support.py` owns deterministic customer support decisions.
- `app/store.py` owns SQLite order, ticket and event operations.
- `app/replay.py` runs each deterministic case against a fresh temporary database.
- `fixtures/` contains synthetic seed records and golden cases.
- `playbooks/` contains support instructions for the upcoming conversational model.

SQLite is the source of truth for ownership, carrier facts, ticket deduplication and outcomes. AI may interpret a request or propose a playbook change; it cannot choose a customer, bypass policy or claim a write succeeded without a persisted result. No-key mode uses deterministic guided support. Keep customer ownership checks on every read and write, tickets idempotent per open issue, sessions pinned to a playbook version, candidate approval behind replay, rollback available, and held-out cases excluded from patch inputs.

All customer and order data are synthetic. Keep provider secrets on the server. Add and test fault fixtures when the provider integrations are implemented. See `README.md` for walkthroughs and scenario commands.
