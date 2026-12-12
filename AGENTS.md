# Support Replay contributor guide

Follow the Ponytail skill for code changes. Build a runnable slice, add focused test cases, run them, and commit after they pass.

## Setup and commands

- Create an environment and install with `python -m pip install -r requirements.txt`.
- Start the app with `uvicorn app.main:app --reload` and open `http://127.0.0.1:8000`.
- Initialize/reset synthetic fixtures with `python -m app.seed`.
- Run checks with `pytest`.
- Run development replay with `python -m app.replay`. Use `--case CASE_ID` for one scenario, `--split held-out` for the held-out comparison, or `--validate` for dataset integrity.
- Run audio reference checks with `python -m scripts.audio_check`. See `docs/SCENARIOS.md` for the browser, degraded voice, and hosted provider commands.

## Structure and data

- `app/static/` contains the customer storefront and reviewer console.
- `app/support.py` owns deterministic customer support decisions.
- `app/store.py` owns SQLite order, ticket and event operations.
- `app/replay.py` runs each deterministic case against a fresh temporary database.
- `fixtures/` contains synthetic seed records and golden cases.
- `app/cases.py` records case events and derives verified outcomes. `app/turns.py` is the shared guided, chat, and voice support logic.
- `app/voice.py` handles the live call transport. `app/improvement.py` owns candidate replay and approval. `app/patch_worker.py` supplies the model only with the selected failed interaction and current playbook.
- `playbooks/` contains versioned instructions and the fictional store policy.

SQLite is the source of truth for ownership, carrier facts, ticket deduplication and outcomes. AI may interpret a request or propose a playbook change; it cannot choose a customer, bypass policy or claim a write succeeded without a persisted result. No-key mode uses deterministic guided support. Keep customer ownership checks on every read and write, tickets idempotent per open issue, sessions pinned to a playbook version, candidate approval behind replay, rollback available, and held-out cases excluded from patch inputs.

All customer and order data are synthetic. Keep provider secrets on the server. Use fault fixtures to reproduce outages in the demo workspace. See `README.md` for walkthroughs and scenario commands.
