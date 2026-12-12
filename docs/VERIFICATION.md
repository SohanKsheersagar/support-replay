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
