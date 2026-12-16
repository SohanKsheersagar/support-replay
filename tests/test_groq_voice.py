import io
import wave
from collections import OrderedDict
from contextlib import asynccontextmanager
from threading import Event
from time import perf_counter

import httpx
import pytest
from fastapi.testclient import TestClient

from app import cases, gemini, gemini_voice, groq_voice, hosted, limits, providers, speech, store, transcription, voice_turn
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


def test_failed_streaming_setup_uses_groq_and_browser_playback(tmp_path, monkeypatch):
    monkeypatch.setattr(limits, "_WINDOWS", OrderedDict())
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("SUPPORT_REPLAY_CHAT_PROVIDER", "groq")
    monkeypatch.setenv("SUPPORT_REPLAY_TRANSCRIPTION_PROVIDER", "gemini")
    monkeypatch.setenv("SUPPORT_REPLAY_TRANSCRIPTION_MODEL", "gemini-transcribe-live-1")
    monkeypatch.setenv("SUPPORT_REPLAY_TTS", "browser")
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "browser-voice.db")
    store.initialize()
    attempts = []

    @asynccontextmanager
    async def connect(provider=None):
        attempts.append(provider)
        if provider is None:
            raise ConnectionError("Streaming voice is down")
        yield groq_voice.Stream()

    async def transcribe(_pcm):
        assert hosted.speech_model("groq") == "whisper-large-v3-turbo"
        return "Hello there"

    monkeypatch.setattr(transcription, "connect", connect)
    monkeypatch.setattr(groq_voice, "transcribe", transcribe)
    monkeypatch.setattr(providers, "decide", lambda *_: {
        "action": "conversation", "order_id": None, "answer": "Hello!", "model_first_ms": 3,
    })
    with TestClient(app) as browser:
        session = browser.post("/api/sessions", json={"customer_id": "priya"}).json()
        with browser.websocket_connect(f"/ws/voice/{session['session_id']}") as socket:
            assert socket.receive_json()["mode"] == "groq transcription · browser voice"
            socket.send_json({"type": "start"})
            assert socket.receive_json()["type"] == "listening"
            for _ in range(8):
                socket.send_bytes(b"\1\0" * 480)
            socket.send_json({"type": "commit"})
            assert socket.receive_json()["type"] == "transcribing"
            assert socket.receive_json()["text"] == "Hello there"
            assert socket.receive_json()["spoken_text"] == "Hello!"
            assert socket.receive_json()["type"] == "reply_done"
            socket.send_json({"type": "end"})
            assert socket.receive_json()["type"] == "ended"
    assert attempts == [None, "groq"]


def test_groq_429_falls_back_to_gemini_mid_session_and_skips_exhausted_quota(tmp_path, monkeypatch):
    monkeypatch.setattr(limits, "_WINDOWS", OrderedDict())
    monkeypatch.setattr(groq_voice, "_exhausted_until", 0.0)
    monkeypatch.setenv("GROQ_API_KEY", "test-groq")
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini")
    monkeypatch.setenv("SUPPORT_REPLAY_CHAT_PROVIDER", "groq")
    monkeypatch.setenv("SUPPORT_REPLAY_TRANSCRIPTION_PROVIDER", "groq")
    monkeypatch.delenv("SUPPORT_REPLAY_TRANSCRIPTION_MODEL", raising=False)
    monkeypatch.setenv("SUPPORT_REPLAY_TTS", "browser")
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "groq-fallback.db")
    store.initialize()
    groq_calls, gemini_calls = [], []

    async def groq_transcribe(_pcm):
        groq_calls.append(True)
        request = httpx.Request("POST", groq_voice.URL)
        response = httpx.Response(429, headers={"retry-after": "120"}, request=request)
        raise httpx.HTTPStatusError("rate limited", request=request, response=response)

    async def gemini_transcribe(_pcm):
        assert hosted.speech_model("gemini") == "gemini-transcribe-live-1"
        gemini_calls.append(True)
        return "Hello there"

    @asynccontextmanager
    async def gemini_connect():
        import asyncio
        committed = asyncio.Event()

        class Socket:
            async def send(self, raw):
                if "activityEnd" in raw:
                    committed.set()

            async def __aiter__(self):
                yield '{"setupComplete": {}}'
                await committed.wait()
                yield '{"serverContent": {"inputTranscription": {"text": "Second call"}}}'
                await asyncio.sleep(5)

        yield gemini_voice.Stream(Socket())

    monkeypatch.setattr(groq_voice, "transcribe", groq_transcribe)
    monkeypatch.setattr(gemini_voice, "transcribe", gemini_transcribe)
    monkeypatch.setattr(gemini_voice, "connect", gemini_connect)
    monkeypatch.setattr(providers, "decide", lambda *_: {
        "action": "conversation", "order_id": None, "answer": "Hello!", "model_first_ms": 3,
    })
    with TestClient(app) as browser:
        sid = browser.post("/api/sessions", json={"customer_id": "priya"}).json()["session_id"]
        with browser.websocket_connect(f"/ws/voice/{sid}") as socket:
            assert socket.receive_json()["mode"] == "groq transcription · browser voice"
            for _ in range(2):
                socket.send_json({"type": "start"})
                assert socket.receive_json()["type"] == "listening"
                for _ in range(8):
                    socket.send_bytes(b"\1\0" * 480)
                socket.send_json({"type": "commit"})
                assert socket.receive_json()["type"] == "transcribing"
                assert socket.receive_json()["text"] == "Hello there"
                assert socket.receive_json()["spoken_text"] == "Hello!"
                assert socket.receive_json()["type"] == "reply_done"
            socket.send_json({"type": "end"})
            assert socket.receive_json()["type"] == "ended"
        assert len(groq_calls) == 1 and len(gemini_calls) == 2

        sid2 = browser.post("/api/sessions", json={"customer_id": "priya"}).json()["session_id"]
        with browser.websocket_connect(f"/ws/voice/{sid2}") as socket:
            assert socket.receive_json()["mode"] == "gemini transcription · browser voice"
            socket.send_json({"type": "start"})
            assert socket.receive_json()["type"] == "listening"
            socket.send_json({"type": "commit"})
            assert socket.receive_json()["type"] == "transcribing"
            assert socket.receive_json()["text"] == "Second call"
            socket.send_json({"type": "end"})
            assert socket.receive_json()["type"] == "ended"
        assert len(groq_calls) == 1

    ev1 = [e["detail"] for e in cases.evidence(cases.identity(sid)) if e["kind"] == "provider_failure"]
    ev2 = [e["detail"] for e in cases.evidence(cases.identity(sid2)) if e["kind"] == "provider_failure"]
    assert ev1[0]["failure"] == "transcription_fallback" and ev1[0]["status"] == 429 and ev1[0]["fallback"] == "gemini"
    assert ev2[0]["failure"] == "transcription_fallback" and ev2[0]["status"] == 429 and ev2[0]["fallback"] == "gemini"
