# Host a reviewer demo

Use one HTTPS web service. A reviewer opens its link and grants microphone access in their browser. The server sends speech to the configured transcription API, sends the resulting text to the configured chat model, and runs Kokoro and SQLite on the server. Reviewers need no model installation or API key.

## Choose chat and transcription

| Profile | Chat provider | Transcription provider | Server secrets |
| --- | --- | --- | --- |
| Verified reviewer profile, voice after each pause | `groq` | `groq` | `GROQ_API_KEY` |
| Streaming captions | `gemini` | `gemini` | `GEMINI_API_KEY` |
| Compare Groq chat with partial captions | `groq` | `gemini` | `GROQ_API_KEY`, `GEMINI_API_KEY` |
| Existing OpenAI setup | `openai` | `openai` | `OPENAI_API_KEY` |
| Guided preview | `off` | `off` | None |

Set `SUPPORT_REPLAY_CHAT_PROVIDER` and `SUPPORT_REPLAY_TRANSCRIPTION_PROVIDER` to the values shown. Set `SUPPORT_REPLAY_CHAT_MODEL` to a supported model ID if you want to override the provider's default. The defaults are Gemini 3.1 Flash-Lite, Groq-hosted GPT-OSS 20B, and GPT-5.4 mini. A fresh replay approval is required when switching the provider or model for an improved playbook.

To reproduce the Gemini comparison, set `SUPPORT_REPLAY_CHAT_MODEL=gemini-3.5-flash-lite` and `SUPPORT_REPLAY_TRANSCRIPTION_MODEL=gemini-transcribe-live-1`. The first model handles chat and the second handles live speech recognition. Kokoro generates the spoken reply in both profiles. [Verification results](VERIFICATION.md#gemini-and-groq-comparison)

The app sends natural language to one configured model. Guided actions go directly to the backend. The backend checks permissions, validates tool arguments, decides whether to perform an order lookup or ticket write, and owns the case state. Add a second chat model only to compare performance or replace the configured one.

Google lists free tiers for Gemini 3.1 Flash-Lite and Gemini Transcribe Live 1. Quotas apply and free-tier inputs can be used to improve Google products. Use the fictional customer data when sharing the demo. [Gemini pricing](https://aistudio.google.com/docs/pricing#gemini-transcribe-live-1) · [Get a Gemini key](https://aistudio.google.com/apikey)

Groq's free plan includes GPT-OSS 20B and Whisper Large V3 Turbo. With Groq selected for speech, the browser still detects pauses and interruption, and the server sends one utterance at a time after a pause. Gemini's streaming mode also shows partial transcripts. [Groq speech-to-text](https://console.groq.com/docs/speech-to-text) [Groq model and limits](https://console.groq.com/docs/rate-limits)

## Deploy on Render

1. Create a **Web Service**, connect the public repository, and choose **Docker**. The image installs CPU PyTorch and downloads the public Kokoro assets during the build.
2. For the voice demo, start with 2 GB RAM and one Web Service instance. Measure latency and adjust after a reviewer-style call. Configure an HTTP health check at `/`.
3. Add the selected provider keys as secrets and the provider choices as environment variables. Keep `SUPPORT_REPLAY_VOICE_FIXTURES=0` for reviewers testing the real microphone flow.
4. For persistent reviewer state, mount a disk at `/var/data` and set `SUPPORT_REPLAY_DB=/var/data/support-replay.db`. Check that the service user can write to the mount. The app initializes synthetic data on first startup.
5. Visit the HTTPS URL and test a microphone call, a repeat chat, and the reviewer console before sharing the link.

Render supports WebSockets and provides HTTPS. Free web services sleep when idle and lose local SQLite state on restart, so use them for a disposable guided preview. An always-on instance and persistent disk are paid. [Render WebSockets](https://render.com/docs/websocket) · [Free service limits](https://render.com/docs/free) · [Persistent disks](https://render.com/docs/disks)

This is a deployment recipe. As of December 15, 2026, Vercel reports no project linked to this repository. The FastAPI app expects a writable SQLite database alongside the Kokoro runtime. Vercel Functions have a read-only application filesystem and temporary scratch space. Use the container deployment above to verify the application with persistent workspace state. [Vercel filesystem support](https://vercel.com/docs/functions/runtimes#file-system-support)
