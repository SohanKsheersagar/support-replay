# Verification record

## Results

- **Pytest:** 23 passed. Covers scoped customer operations, independent browser workspaces, concurrent ticket deduplication, uncertain writes, human resolution from evidence, version pinning/rollback, WebSocket generations, model argument validation, and fixture release isolation.
- **Golden replay:** 10 development and 10 held-out cases passed using the shared deterministic support service. The approval gate rejected the deliberately overbroad fixture and approved the narrower fixture. The held-out dataset is outside the candidate worker and development gate.
- **Recorded audio:** all three fixture checks passed for waveform integrity and reference transcripts. A headless Chromium microphone check fed the recorded spoken-ID audio into the browser capture pipeline and checked 20 ms WebSocket PCM frames against a mocked transcriber with partial and final text.
- **Walkthrough:** [90-second browser recording](walkthrough.mp4). Uses scripted utterances and real local Kokoro output. Playback interruption, ticket reuse, replacement evidence, and rollback were verified by the browser test. The recording shows the browser screen; it has no audio track.
- **Live OpenAI:** the provider is implemented. Hosted transcription, live reasoning and drafting, and the live approval run remain unverified because no OpenAI API key was configured. See [SR-06](../TICKETS.md) for the remaining acceptance checks.

## Fixture voice timing

Warmed Kokoro 0.9.4 with `af_heart` on an Apple M4 Mac with 16 GB RAM. Headless Chromium reached Uvicorn over loopback. The browser calculates first audio from its Web Audio output timestamp after a scripted turn commit. Hosted transcription and reasoning are bypassed. Interrupt timing measures the browser stop call, with no external audio loopback measurement.

| Browser measure | Samples | Median | p95 |
| --- | ---: | ---: | ---: |
| Ordinary reply to first audio | 6 | 295 ms | 375 ms |
| Tool reply to first audio | 6 | 353 ms | 369 ms |

The recorded interruption stop was below the browser's 0.1 ms measurement precision. A separate walkthrough run recorded 0.1 ms. In the recorded walkthrough, tool processing took 3.4–5.9 ms and the first TTS chunk arrived 355–357 ms after the scripted commit. The p95 values above are nearest-rank estimates with six samples each. These are fixture results. The live latency targets still require a measured browser run with OpenAI connected.

Ordinary samples (ms) were `272.7, 274.3, 294.2, 295.2, 299.4, 374.6`. Tool samples (ms) were `327.7, 333.3, 348.1, 358.2, 361.9, 368.5`.

Reproduce the browser checks using [the scenario guide](SCENARIOS.md).

## Configurable hosted models

The hosted configuration change passed 28 tests and both golden splits. Mocked Gemini and Groq protocol checks verified complete tool arguments before backend execution, Gemini interim and final transcription, and replay approval scoped to the configured chat model. A hosted call and Docker build were unavailable in this environment. See [hosting](HOSTING.md).

## Live Groq reviewer check

The configured `groq/openai/gpt-oss-20b` model responded in the browser and through the app's HTTP handlers. The first live pass exposed clear requests that received prose without a tool call. The revised prompt and scoped fallback recovered tracking and valid refunds while preserving clarification and ownership checks. A synthetic browser workspace verified ticket reuse, the dispatch transition, a reasoning-outage fallback, and a live playbook draft.

The final local suite passed 34 tests, all 20 golden conversations, and all three audio reference checks. A Chromium run also exercised local Kokoro `af_heart` playback and barge-in. The recorded microphone fixture verified PCM capture and permission recovery with a mocked speech provider.

The Groq key covers deployed chat in the current configuration. Live browser speech needs a configured Gemini or OpenAI transcription key. Kokoro synthesis runs locally and needs no key. No live speech provider was configured for this check.

A live Groq replay also passed the release gate. The seeded baseline passed 7 of 10 development cases with zero correct handoffs. The candidate passed 10 of 10 with three correct handoff steps and zero replay violations. Approval, the fresh-session handoff, version pinning, and rollback passed. Earlier attempts exposed provider rate limits and a missed tool choice. The replay now respects rate-limit resets, and verified requests can follow the guided route when a model does not return a usable tool action.

## Groq voice-to-voice check

Groq Whisper Large V3 Turbo passed all three recorded caller checks. Chromium also passed the full microphone-to-speaker flow with a synthetic caller recording, live Groq transcription, Groq GPT-OSS tool selection, and the local Kokoro reply. Denied microphone permission recovered to guided support. Groq sends completed utterances after pauses, so this mode does not show live partial captions.

## Conversational scope regression

The reported Arjun and charger conversation reproduced the problem: the repeat and price turns both caused carrier lookups. The corrected app passed 53 tests and both golden splits. The configured chat API and a live browser test with recorded caller audio verified the correction. Spoken tracking made one carrier lookup; repeating, asking for the price, asking about model identity or DSA, and asking for another customer's order made zero tool calls. Separate API checks covered unavailable delivery details, nonexistent and malformed order numbers, and clarification followed by an item name.
