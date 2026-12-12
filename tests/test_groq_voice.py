import io
import wave

import pytest
from fastapi.testclient import TestClient

from app import groq_voice, hosted, providers, speech, store
from app.main import app


def test_wav_transport_uses_browser_pcm():
    pcm = b"\x11\x22" * 480
    with wave.open(io.BytesIO(groq_voice.wav(pcm)), "rb") as audio:
        assert (audio.getnchannels(), audio.getsampwidth(), audio.getframerate()) == (1, 2, 24000)
        assert audio.readframes(480) == pcm


@pytest.mark.parametrize("unavailable", [False, True])
def test_one_groq_key_handles_chat_and_committed_browser_audio(tmp_path, monkeypatch, unavailable):
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    monkeypatch.setenv("SUPPORT_REPLAY_CHAT_PROVIDER", "groq")
    monkeypatch.setenv("SUPPORT_REPLAY_TRANSCRIPTION_PROVIDER", "groq")
    monkeypatch.delenv("SUPPORT_REPLAY_TRANSCRIPTION_MODEL", raising=False)
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "groq-voice.db")
    store.initialize()
    monkeypatch.setattr(speech, "warm", lambda: None)
    monkeypatch.setattr(speech, "render", lambda _: b"\x00\x00" * 480)
    monkeypatch.setattr(providers, "decide", lambda *_: {
        "action": "tracking", "order_id": "10421", "model_first_ms": 3.0,
    })
    assert hosted.speech_model() == "whisper-large-v3-turbo"
    observed = []

    async def transcribe(pcm):
        observed.append(pcm)
        if unavailable:
            raise ValueError("test transcription failure")
        return "Track my running shoes"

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
            if unavailable:
                assert socket.receive_json()["type"] == "unavailable"
            else:
                assert socket.receive_json()["text"] == "Track my running shoes"
                assert "4–7 p.m." in socket.receive_json()["text"]
                assert socket.receive_bytes()[4:] == b"\x00\x00" * 480
                while (packet := socket.receive()).get("bytes"):
                    pass
                assert "reply_done" in packet["text"]
                socket.send_json({"type": "end"})
                assert socket.receive_json()["type"] == "ended"
            assert observed == [pcm * 8]
