# Support Replay

**Verify what happened across support channels, then use those outcomes to decide whether to ship an agent change.** Support Replay is an independently branded portfolio prototype built around fictional customer conversations and synthetic order data.

The demo includes guided support, typed chat, and a reviewer timeline with carrier and ticket evidence. A simulated back-office dispatch can verify human resolution. See [TICKETS.md](TICKETS.md) for the voice and replay work.

## Run locally

```sh
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m app.seed
uvicorn app.main:app --reload
```

Open `http://127.0.0.1:8000` and select a demo customer. Use `/console` for the reviewer console; the current session is saved in browser local storage for that page. This stage needs no API key. The browser voice path will require HTTPS when deployed; localhost is supported by browsers for microphone access.

The browser's **Reset demo** button clears tickets and events for its workspace. The seed command resets the entire selected SQLite database. It uses `support_replay.db` by default and accepts an alternate path through `SUPPORT_REPLAY_DB`. Never put real customer data in this prototype.

## Checks

```sh
pytest
python -m app.replay
python -m app.replay --case tracking-confirmed
python -m app.replay --split held-out
python -m app.replay --validate
```

There are 20 synthetic golden cases: 10 development and 10 held-out. Each case uses a temporary SQLite database. See [the fixture dictionary](fixtures/README.md) for the split, policy labels, and grading fields.

## Scenario status

| Scenario | Entry point | Current result |
| --- | --- | --- |
| Confirmed delivery window | Storefront → Check order status | Shows fixture-backed window |
| Delayed parcel with unknown ETA | Select Arjun's order 20531 → Check order status | States that no estimate is confirmed |
| Delivered but reported missing | Select Meera's order 30641 → Report missing delivery | Persists human handoff and reference |
| Repeat delivery report | Click report again | Reuses open ticket and records repeat contact |
| Cross-account order access | API with another customer's order ID | Rejected by scoped query |
| Chat follow-up | Open a second Meera session and ask about the same missing parcel | Reuses the ticket and records repeat contact |
| Human resolution | Console → Confirm replacement dispatch | Records evidence and closes the handoff |
| Carrier and ticket failures | Storefront → Demo faults | Shows last verified facts, a failed write, or a recovered ticket |
| Playbook replay, approval and rollback | Enable the session playbook in chat, report Meera's appliance missing, and analyze it in the console | Compares and gates fixture candidates |
| Live voice | See the ticket file | Pending |

Fixtures live in `fixtures/seed.json`. The deterministic support rules are in `app/support.py`, and SQLite ownership, ticket, and event operations are in `app/store.py`. The conversational model will load the playbook in a later stage.

## Walkthrough script

1. Select Meera Iyer and report order 30641 as missing.
2. Note the persisted `SR-…` ticket reference in the conversation.
3. Report the same parcel again and observe that the existing ticket is reused.
4. Open the reviewer console and review `ticket_created` and `repeat_contact` events.

This is the current guided-support walkthrough; the requested 90-second voice and improvement-loop recording will be produced after those stages exist. No live provider cost or latency is measured in this stage.
