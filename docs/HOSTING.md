# Host a reviewer demo

Use one HTTPS web service. A reviewer opens its link and grants microphone access in their browser. The server sends speech to the configured transcription API, sends the resulting text to the configured chat model, and stores case state in SQLite. Reviewers need no model installation or API key. The lightweight Docker image uses browser speech synthesis. Local voice installations use Kokoro.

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

Vercel supports WebSockets on Fluid Compute. A Vercel deployment of this app needs shared storage for its reviewer state because Functions have temporary scratch space. [Python WebSockets on Vercel](https://vercel.com/i/wsgi-vs-asgi) · [Vercel filesystem support](https://vercel.com/docs/functions/runtimes#file-system-support)
