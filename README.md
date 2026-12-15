# Support Replay

**Support Replay is a voice and chat agent for post-purchase ecommerce support.** This independent portfolio prototype uses fictional customers, orders, and payments. A reviewer can trace a missing delivery from the initial report to a persisted handoff and a simulated replacement dispatch.

Try the [live voice and chat demo](https://support-replay.vercel.app/) or watch the [90-second browser walkthrough](docs/walkthrough.mp4). The demo uses Gemini for conversation, Groq for speech recognition, and Kokoro for playback. See [the verification record](docs/VERIFICATION.md) for the fixture and live-provider results.

## How the feedback loop works

1. Select Meera, enable **Try this session’s playbook in chat**, and send “My kitchen appliance never arrived.” The seeded baseline repeats the delivery scan and misses the handoff.
2. In the **Reviewer console**, choose **Analyze failed turn**. The console links back to the caller message and tool evidence. In live mode the model drafts a versioned playbook with an explicit delivery dispute action. Guided mode uses a seeded proposal.
3. Run both versions on the same 10 development cases with fresh synthetic data. The gate requires a corrected handoff on different wording, all cases passing, and no violations. **Load overbroad candidate** demonstrates a rejection because it opens tickets for routine tracking. The 10 held-out cases are reserved for a separate check.
4. Approve the passing change for new sessions. Existing sessions retain their version. Follow up on the same order in chat to see the same ticket, then confirm the replacement in the console to record a human-assisted resolution. Use **Roll back playbook** to restore the previous version for new sessions.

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

Install `espeak-ng` and run `python -m pip install -r requirements-voice.txt`. Copy `.env.example` to the ignored `.env`. To reproduce the verified voice setup, set `GROQ_API_KEY` and set both `SUPPORT_REPLAY_CHAT_PROVIDER` and `SUPPORT_REPLAY_TRANSCRIPTION_PROVIDER` to `groq`. Start `uvicorn app.main:app --env-file .env`. The first Kokoro start downloads public model weights and warms `af_heart`.

Choose **Talk to support** and allow microphone access. If speech or audio fails, continue in the same chat. Use `SUPPORT_REPLAY_VOICE_FIXTURES=1` for scripted calls and local synthesis without hosted API calls.

Chat and transcription are configured separately. One Groq key can handle both when both providers are set to `groq`. Groq transcribes after each pause. Gemini also supports partial transcription while the caller speaks. The [hosting guide](docs/HOSTING.md) lists model settings and steps for deploying an HTTPS reviewer demo.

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

Fixtures live in `fixtures/seed.json`. With a provider configured, the model selects support actions and writes replies using the conversation and verified results. Live support reports missing parcels to a simulated human queue and keeps refund questions on the open review. The intentionally faulty baseline is available through the session playbook checkbox and reviewer replay. The backend uses Neon PostgreSQL on Vercel and SQLite locally. Guided support and provider failures use verified backend responses.

The [store handbook](playbooks/store-policy.md) powers policy answers and return decisions in chat and voice. Choose **Store policies** to read it, or start as Rhea Rao to test the footwear and headphone rules.

Older turns are summarized in the background as a conversation grows. The model receives the summary and recent turns from the same session. The reviewer console keeps the full transcript, and **Reset demo** clears both the transcript and its summary.

## Walkthrough

Watch the [90-second browser recording](docs/walkthrough.mp4), or follow the [scenario guide](docs/SCENARIOS.md) to run the walkthrough yourself. The recording uses scripted caller inputs, local Kokoro, and a deterministic replay gate. The guide also includes commands for microphone checks, the golden datasets, the recorded audio fixtures, and the hosted walkthrough.

See [verification results](docs/VERIFICATION.md) for timing measurements and the hardware used.

The fictional storefront includes paid totals, demo payment methods, return eligibility, and demo refund destinations. See [order and refund scenarios](docs/SCENARIOS.md#order-details-and-demo-refunds).
