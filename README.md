# Support Replay

**Verify what happened across support channels, then use those outcomes to decide whether to ship an agent change.** Support Replay is an independently branded portfolio prototype built around fictional customer conversations and synthetic order data.

The demo includes guided support, typed chat, and a reviewer timeline with carrier and ticket evidence. A simulated back-office dispatch can verify human resolution. The voice and playbook release paths are implemented. See [the ticket log](TICKETS.md) and [verification results](docs/VERIFICATION.md) for evidence and the remaining hosted checks.

## Run locally

```sh
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m app.seed
uvicorn app.main:app --reload
```

Open `http://127.0.0.1:8000` and select a demo customer. Use `/console` for the reviewer console; the current session is saved in browser local storage for that page. This stage needs no API key. Microphone capture works on localhost or an HTTPS origin.

The browser's **Reset demo** button clears tickets, events, and simulated refunds for its workspace. The seed command resets the entire selected SQLite database. It uses `support_replay.db` by default and accepts an alternate path through `SUPPORT_REPLAY_DB`. Never put real customer data in this prototype.

## Run live browser voice

Install `espeak-ng` and run `python -m pip install -r requirements-voice.txt`. Copy `.env.example` to the ignored `.env`, set `GEMINI_API_KEY`, and start `uvicorn app.main:app --env-file .env`. The first Kokoro start downloads public model weights and warms `af_heart`.

Choose **Talk to support** and allow microphone access. If speech or audio fails, continue in the same chat. Use `SUPPORT_REPLAY_VOICE_FIXTURES=1` for scripted calls and local synthesis without hosted API calls.

Chat and transcription are configured separately. One Groq key can handle both when both providers are set to `groq`. Groq transcribes after each pause. Gemini also supports partial transcription while the caller speaks. The [hosting guide](docs/HOSTING.md) lists model settings and an HTTPS reviewer deployment.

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
| Voice and barge-in | Talk to support or enable the voice fixture | Live Groq microphone-to-speaker check passed with a recorded caller. Gemini and OpenAI streaming providers are separate options. |

Fixtures live in `fixtures/seed.json`. The deterministic support rules are in `app/support.py`, and SQLite ownership, ticket, and event operations are in `app/store.py`. The conversational model will load the playbook in a later stage.

## Walkthrough

Watch the [90-second browser recording](docs/walkthrough.mp4), or follow the [scenario guide](docs/SCENARIOS.md) to run the walkthrough yourself. The recording uses scripted caller inputs, local Kokoro, and a deterministic replay gate. The guide also includes commands for microphone checks, the golden datasets, the recorded audio fixtures, and the hosted walkthrough.

See [verification results](docs/VERIFICATION.md) for timing measurements and the hardware used.

The fictional storefront includes paid totals, demo payment methods, return eligibility, and demo refund destinations. See [order and refund scenarios](docs/SCENARIOS.md#order-details-and-demo-refunds).
