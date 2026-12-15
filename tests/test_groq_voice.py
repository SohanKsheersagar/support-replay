import io
import wave
from threading import Event
from time import perf_counter

import pytest
from fastapi.testclient import TestClient

from app import cases, gemini, groq_voice, hosted, providers, speech, store, voice_turn
from app.main import app


def test_wav_transport_uses_browser_pcm():
    pcm = b"\x11\x22" * 480
    with wave.open(io.BytesIO(groq_voice.wav(pcm)), "rb") as audio:
        assert (audio.getnchannels(), audio.getsampwidth(), audio.getframerate()) == (1, 2, 24000)
        assert audio.readframes(480) == pcm


@pytest.mark.parametrize("failure", [None, "transcription", "deadline", "incomplete"])
def test_one_groq_key_handles_chat_and_committed_browser_audio(tmp_path, monkeypatch, failure):
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    monkeypatch.setenv("SUPPORT_REPLAY_CHAT_PROVIDER", "groq")
    monkeypatch.setenv("SUPPORT_REPLAY_TRANSCRIPTION_PROVIDER", "groq")
    monkeypatch.delenv("SUPPORT_REPLAY_TRANSCRIPTION_MODEL", raising=False)
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "groq-voice.db")
    store.initialize()
    monkeypatch.setattr(speech, "warm", lambda: None)
    monkeypatch.setattr(speech, "render", lambda _: b"\x00\x00" * 480)
    release = Event()
    if failure == "deadline":
        monkeypatch.setattr(voice_turn, "REASONING_TIMEOUT_SECONDS", 0.05)

    def decide(*_):
        if failure == "deadline":
            release.wait(timeout=1)
        if failure == "incomplete":
            gemini.read_stream(['data: {"candidates":[{"finishReason":"MAX_TOKENS"}]}'], perf_counter())
        return {"action": "tracking", "order_id": "10421", "model_first_ms": 3.0}

    monkeypatch.setattr(providers, "decide", decide)
    assert hosted.speech_model() == "whisper-large-v3-turbo"
    observed = []

    async def transcribe(pcm):
        observed.append(pcm)
        if failure == "transcription":
            raise ValueError("test transcription failure")
        return "Hello, how are you?" if failure else "Track my running shoes"

    monkeypatch.setattr(groq_voice, "transcribe", transcribe)
    pcm = b"\x10\x00" * 480
    with TestClient(app) as browser:
        session = browser.post("/api/sessions", json={"customer_id": "priya"}).json()
        assert session["voice_available"]
        with browser.websocket_connect(f"/ws/voice/{session['session_id']}") as socket:
            assert "groq transcription" in socket.receive_json()["mode"]
            socket.send_json({"type": "start"})
            assert socket.receive_json()["type"] == "listening"
            for _ in range(8):
                socket.send_bytes(pcm)
            assert not observed
            socket.send_json({"type": "commit"})
            assert socket.receive_json()["type"] == "transcribing"
            if failure == "transcription":
                assert socket.receive_json()["type"] == "unavailable"
            else:
                transcript = socket.receive_json()["text"]
                reply = socket.receive_json()["text"]
                if failure:
                    assert transcript == "Hello, how are you?"
                    assert reply == "Live support is having trouble responding. Please try again in a moment."
                    release.set()
                else:
                    assert transcript == "Track my running shoes"
                    assert "4–7 p.m." in reply
                assert socket.receive_bytes()[4:] == b"\x00\x00" * 480
                while (packet := socket.receive()).get("bytes"):
                    pass
                assert "reply_done" in packet["text"]
                socket.send_json({"type": "end"})
                assert socket.receive_json()["type"] == "ended"
            assert observed == [pcm * 8]
    if failure in {"deadline", "incomplete"}:
        events = cases.evidence(cases.identity(session["session_id"]))
        result = next(event["detail"] for event in events if event["kind"] == "reply")
        timing = next(event["detail"] for event in events if event["kind"] == "turn_timing")
        reason = "provider timed out (TimeoutError)" if failure == "deadline" else "provider stopped early (MAX_TOKENS)"
        assert result["provider_failure"] == reason and not result["tools"]
        assert timing["reasoning_ms"] >= 0 and "model_first_ms" not in timing
