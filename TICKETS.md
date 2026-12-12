# Support Replay tickets

For each ticket, record implementation and test results here. Commit and push the code, tests, and ticket update together after the checks pass.

| Ticket | Status | Scope and acceptance |
| --- | --- | --- |
| SR-01 | Done | Case continuity for guided support, typed chat, and voice input. Persist turns and tool evidence. Track repeat contacts. Verify human resolution from a back-office event. Exercise carrier failure and ticket write failure or lost response. |
| SR-02 | Done | Build the 20-case conversation corpus with 10 development and 10 held-out cases. Validate the split and fixtures. Exercise case behavior and isolate replay data. |
| SR-03 | Done (fixture gate) | Analyze a failed session, propose a versioned playbook diff, run replay asynchronously, gate approval, pin session versions, and verify rollback. Include passing and rejected candidates. |
| SR-04 | Implemented · live verification pending | Integrate OpenAI transcription and tool calling, warm local Kokoro, and implement browser voice streaming, push-to-talk, interruption, fallbacks, and timing. |
| SR-05 | Done (fixture acceptance) | Add three runnable audio checks, the walkthrough, final scenario matrix, setup, and measured evidence. Record which scenarios ran with live providers and which used fixtures. |
| SR-06 | Hosted Groq chat, replay, and browser voice verified | Run all three WAV checks against hosted transcription, the live browser call and interruption, the live draft/replay/approval sequence, and the warmed end-to-end timing sample. Update the evidence with actual metrics and API charges. |
| SR-07 | Implemented · hosted smoke test pending | Add configurable Gemini, Groq, and OpenAI chat models. Add Gemini live transcription and document an HTTPS reviewer deployment. |
| SR-08 | Done | Stress-test live Groq with synthetic data, harden tool selection, and rerun the browser reviewer flow. |
| SR-09 | Done | Use the existing Groq key for voice-to-voice turns via Whisper transcription, then verify and start the local call server. |
| SR-10 | Done | Reproduce the repeated tracking reply and verify the voice and chat boundaries for unsupported requests, out-of-scope questions, repeats, and wrong orders. |
| SR-11 | Done | Respond naturally to requests to repeat, using existing facts without another lookup. |
| SR-12 | Done | Seed order and payment details. Explain return eligibility, offer a refund destination, and queue one simulated refund per order per workspace. |

The initial guided support foundation is published in commit `250a5bb`. It passed nine tests and three seed replay cases.

- **SR-01** — `python3 -m pytest -q` passed 13 tests. Three seed replays and browser JavaScript syntax checks passed. The voice-to-chat scenario called the shared voice turn handler with fixture input. Live browser voice is tracked in SR-04.
- **SR-02** — 16 pytest tests passed. Dataset validation, all 10 development cases, all 10 held-out cases, and the single cross-channel replay passed. Replay databases are scoped to the current execution so background comparisons can run alongside live traffic.
- **SR-03** — 18 pytest tests passed. The seeded baseline missed a handoff, the overbroad fixture was rejected, and the narrower fixture passed development replay and the approval, pinning, and rollback checks. The analysis and replay outage paths were exercised. This gate uses the fixture parser. Hosted model drafting and evaluation are tracked in SR-04.
- **SR-04** — 22 pytest tests passed. Tests cover completed tool arguments, an invalid action fallback, ordered audio frames, an interruption after ticket commit, and TTS/transcription fallback. Local Kokoro `af_heart` generated PCM successfully. The OpenAI API key was unavailable for hosted transcription, drafting, and live replay.
- **SR-05** — 23 pytest tests, 20 golden replays, three audio reference checks, the Chromium PCM/permission check, and the full fixture browser walkthrough passed. See [the recording and timing](docs/VERIFICATION.md).
- **SR-06** — No key was configured during verification. Use the live walkthrough in [SCENARIOS.md](docs/SCENARIOS.md) with a provider key. The recommended setup uses Gemini for chat and streaming speech.
- **SR-07** — 28 pytest tests, 20 golden replays, and three audio reference checks passed. Mocked transport checks covered Gemini speech and chat, Groq tool arguments, and model changes. The container build and external deployment remain unverified because Docker was unavailable and no provider key was configured. See [hosting setup](docs/HOSTING.md).
- **SR-08** — 34 pytest tests, all 20 golden conversations, and three audio checks passed. Live Groq chat and draft checks passed. The live baseline passed 7 of 10 development cases and the candidate passed 10 of 10 with zero violations. Approval, a fresh-session handoff, a pinned baseline session, and rollback all passed. The Chromium fixture walkthrough used real local Kokoro synthesis. Hosted microphone transcription still needs a provider key.
- **SR-09** — 37 pytest tests passed. All three synthetic WAV checks passed with live Groq transcription. Chromium captured a synthetic microphone recording, sent it to Groq Whisper, looked up the correct order with Groq chat, and played the reply with local Kokoro. Voice is configured on localhost using the existing Groq key.
- **SR-10** — Reproduced the reported tracking loop with live Groq. Fixed repeat playback, unsupported fields, order clarification, and out-of-scope prompts. All 53 pytest tests, 20 golden cases, and three audio reference checks passed. Live browser verification used Groq microphone transcription and Kokoro playback. Only the initial tracking question called a tool across six spoken turns.
- **SR-11** — The recap preserves the saved delivery facts, removes the scan detail from spoken repeats, and makes no additional lookup or ticket write. Regression checks cover a repeated recap.
- **SR-12** — All 60 pytest tests, 20 golden replays, three audio reference checks, and the hosted Groq scope checks passed. Chromium fed synthetic microphone audio to live Groq transcription and played Kokoro replies for tracking, a natural recap, price, and an eligible return. The spoken wallet choice queued one simulated ₹5,499 refund. Guided browser checks covered the original payment choice and the final-sale denial. Automated tests also cover foreign-order isolation, a shipped order, an expired return window, a missing-delivery report, and duplicate refund requests.
