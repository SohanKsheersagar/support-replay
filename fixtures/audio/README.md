# Synthetic caller recordings

The committed WAV files use Kokoro `af_heart` as the synthetic caller voice. Each file is mono PCM16 at 24 kHz. The background noise fixture adds deterministic filtered noise. The manifest records the spoken text, expected order and outcome, and interruption timing.

```sh
python -m scripts.audio_check
python -m scripts.audio_check --case spoken-id
python -m scripts.record_fixtures
```

Offline mode verifies WAV integrity and runs the written reference transcripts through the support service. The automated browser mic check uses `spoken-id.wav` to exercise PCM capture and a mocked transcriber. The browser walkthrough separately exercises barge-in against local Kokoro playback.

With an `OPENAI_API_KEY` in the environment, `python -m scripts.audio_check --live` streams the recorded inputs through the hosted transcription endpoint before it grades order selection and outcome. The hosted mode requires an API account. The interruption clip pair is checked for correct order selection here. Playback interruption is checked by the browser script.
