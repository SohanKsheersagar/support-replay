# Host a reviewer demo

Use one HTTPS web service. A reviewer opens its link and grants microphone access in their browser. The server sends speech to the configured transcription API and sends the resulting text to the configured chat model. Reviewers need no model installation or API key. The Vercel container uses Kokoro and Neon PostgreSQL. The lightweight Render image uses browser speech synthesis and SQLite by default.

## Choose chat and transcription

| Profile | Chat provider | Transcription provider | Server secrets |
| --- | --- | --- | --- |
| Verified reviewer profile, voice after each pause | `groq` | `groq` | `GROQ_API_KEY` |
| Streaming captions | `gemini` | `gemini` | `GEMINI_API_KEY` |
| Compare Groq chat with partial captions | `groq` | `gemini` | `GROQ_API_KEY`, `GEMINI_API_KEY` |
| Existing OpenAI setup | `openai` | `openai` | `OPENAI_API_KEY` |
| Guided preview | `off` | `off` | None |

Set `SUPPORT_REPLAY_CHAT_PROVIDER` and `SUPPORT_REPLAY_TRANSCRIPTION_PROVIDER` to the values shown. Set `SUPPORT_REPLAY_CHAT_MODEL` to a supported model ID if you want to override the provider's default. The defaults are Gemini 3.1 Flash-Lite, Groq-hosted GPT-OSS 20B, and GPT-5.4 mini. A fresh replay approval is required when switching the provider or model for an improved playbook.

To reproduce the Gemini comparison, set `SUPPORT_REPLAY_CHAT_MODEL=gemini-3.5-flash-lite` and `SUPPORT_REPLAY_TRANSCRIPTION_MODEL=gemini-transcribe-live-1`. The first model handles chat and the second handles live speech recognition. If streaming transcription fails during setup and a Groq key is configured, the call can start with Groq Whisper. [Verification results](VERIFICATION.md#gemini-and-groq-comparison)

The app sends natural language to one configured model. Guided actions go directly to the backend. The backend checks permissions, validates tool arguments, decides whether to perform an order lookup or ticket write, and owns the case state. Add a second chat model only to compare performance or replace the configured one.

Google lists free tiers for Gemini 3.1 Flash-Lite and Gemini Transcribe Live 1. Quotas apply and free-tier inputs can be used to improve Google products. Use the fictional customer data when sharing the demo. [Gemini pricing](https://aistudio.google.com/docs/pricing#gemini-transcribe-live-1) · [Get a Gemini key](https://aistudio.google.com/apikey)

Groq's free plan includes GPT-OSS 20B and Whisper Large V3 Turbo. With Groq selected for speech, the browser still detects pauses and interruption, and the server sends one utterance at a time after a pause. Gemini's streaming mode also shows partial transcripts. [Groq speech-to-text](https://console.groq.com/docs/speech-to-text) [Groq model and limits](https://console.groq.com/docs/rate-limits)

## Deploy on Render

1. Create a **Web Service**, connect the public repository, and choose **Docker**. The image defaults to `SUPPORT_REPLAY_TTS=browser`, which keeps server-side synthesis out of the 512 MB instance.
2. Run one Web Service instance for the SQLite demo. For a health check, use `/`. To run Kokoro on the server, use an image with the voice dependencies and choose an instance sized for local synthesis.
3. Add the selected provider keys as secrets and the provider choices as environment variables. Keep `SUPPORT_REPLAY_VOICE_FIXTURES=0` for reviewers testing the real microphone flow.
4. For persistent reviewer state, mount a disk at `/var/data` and set `SUPPORT_REPLAY_DB=/var/data/support-replay.db`. Check that the service user can write to the mount. The app initializes synthetic data on first startup.
5. Visit the HTTPS URL and test a microphone call, a repeat chat, and the reviewer console before sharing the link.

Render supports WebSockets and provides HTTPS. Free web services sleep when idle and lose local SQLite state on restart. An always-on instance and persistent disk are paid. [Render WebSockets](https://render.com/docs/websocket) · [Free service limits](https://render.com/docs/free) · [Persistent disks](https://render.com/docs/disks)

## Deploy on Vercel with Neon

1. Select the Container preset explicitly with `vercel project update --framework container --fluid-compute`. Set `PORT=3000` and deploy using `Dockerfile.vercel`. The image includes the Kokoro model and voice files and runs inference on the CPU.
2. Connect a dedicated Neon database and supply the pooled connection string as `DATABASE_URL`. The first boot loads the synthetic fixtures. Live sessions, case events, tickets, and reviewer approvals persist in Neon. Development replay still uses a disposable SQLite database for each case.
3. Set `GROQ_API_KEY` as a production secret. For the reviewer profile, set `SUPPORT_REPLAY_CHAT_PROVIDER=groq`, `SUPPORT_REPLAY_CHAT_MODEL=openai/gpt-oss-20b`, and `SUPPORT_REPLAY_TRANSCRIPTION_PROVIDER=groq`. Use the default `SUPPORT_REPLAY_TTS=kokoro` from the container.
4. Test a live call and the reviewer console from the public HTTPS URL. The call caps at 180 seconds or 30 turns. With Neon configured, every instance shares deployment budgets. The defaults are 60 live call starts and 240 live reasoning requests per hour. Set `SUPPORT_REPLAY_VOICE_CALL_BUDGET` and `SUPPORT_REPLAY_REASONING_BUDGET` to tune those limits for the account's quotas.

Vercel routes the app’s WebSocket on Fluid Compute. The database runs separately from the container. [Container deployment guide](https://vercel.com/kb/guide/docker) · [Vercel WebSockets](https://vercel.com/changelog/websocket-support-is-now-generally-available)

To exercise the PostgreSQL path locally, install `psycopg[binary,pool]` and run `SUPPORT_REPLAY_TEST_POSTGRES_URL=... python -m pytest tests/test_postgres.py` against a disposable UTF-8 database.
