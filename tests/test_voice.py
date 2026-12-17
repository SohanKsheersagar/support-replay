from collections import OrderedDict
from contextlib import asynccontextmanager
import struct
import threading
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import cases, limits, providers, speech, store, transcription, voice
from app.main import app


@pytest.fixture
def browser(tmp_path, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("SUPPORT_REPLAY_VOICE_FIXTURES", "1")
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "voice.db")
    store.initialize()
    with TestClient(app) as client:
        yield client


def start(browser, customer="meera"):
    return browser.post("/api/sessions", json={"customer_id": customer}).json()["session_id"]


def say(socket, text, *, order="30641", fault=None):
    socket.send_json({"type": "start", "order_id": order})
    listening = socket.receive_json()
    socket.send_json({"type": "commit", "fixture_text": text, "fault": fault})
    assert socket.receive_json()["type"] == "transcribing"
    assert socket.receive_json()["text"] == text
    response = socket.receive_json()
    assert response["type"] == "reply"
    assert response["turn"] == listening["turn"]
    return response


def test_voice_stream_sends_ordered_audio_and_keeps_timing(browser, monkeypatch):
    monkeypatch.setattr(speech, "render", lambda _: b"\0\0" * 480)
    sid = start(browser, "priya")
    with browser.websocket_connect(f"/ws/voice/{sid}?fixture=1") as socket:
        assert socket.receive_json()["mode"] == "Deterministic voice fixture"
        reply = say(socket, "Track one zero four two one", order="10421")
        assert "4–7 p.m." in reply["text"]
        assert struct.unpack("<I", socket.receive_bytes()[:4])[0] == reply["turn"]
        while (event := socket.receive()).get("bytes"):
            assert struct.unpack("<I", event["bytes"][:4])[0] == reply["turn"]
        assert "first_tts_ms" in event["text"] and "kokoro_first_chunk_ms" in event["text"]
        socket.send_json({"type": "measurement", "name": "speech_to_transcript", "ms": 11, "turn": reply["turn"]})
        socket.send_json({"type": "measurement", "name": "chunk_to_playback", "ms": 19, "turn": reply["turn"]})
        socket.send_json({"type": "measurement", "name": "first_audible", "ms": 42, "turn": reply["turn"]})
        socket.send_json({"type": "end"})
        assert socket.receive_json()["type"] == "ended"
    events = cases.evidence(cases.identity(sid))
    recorded = {(row["detail"]["name"], row["detail"]["ms"]) for row in events if row["kind"] == "browser_timing"}
    assert {("speech_to_transcript", 11), ("chunk_to_playback", 19), ("first_audible", 42)} <= recorded


def test_long_carrier_reply_keeps_every_word_in_short_audio_chunks():
    text = "The last carrier update for your charger was December 12, 2026, at 8:05 a.m. India Standard Time."
    phrases = list(speech.phrases(text))
    assert " ".join(phrases) == text
    assert len(phrases[0].split()) <= 10 and len(phrases) > 1


def test_barge_in_discards_old_audio_without_undoing_the_ticket(browser, monkeypatch):
    first_synthesis = threading.Event()
    unstick = threading.Event()

    def render(_text):
        if not first_synthesis.is_set():
            first_synthesis.set()
            unstick.wait(timeout=4)
        return b"\0\0" * 480

    monkeypatch.setattr(speech, "render", render)
    first = start(browser)
    assert browser.post("/api/turn", json={
        "session_id": first, "text": "30641 never arrived", "use_playbook": True,
    }).json()["failure"] == "missed_handoff"
    candidate = browser.post("/api/analysis", json={"session_id": first}).json()["candidate"]["id"]
    payload = {"session_id": first, "candidate_id": candidate}
    browser.post("/api/replay", json=payload)
    assert browser.post("/api/approve", json=payload).status_code == 200
    sid = start(browser)
    with browser.websocket_connect(f"/ws/voice/{sid}?fixture=1") as socket:
        socket.receive_json()
        reply = say(socket, "My kitchen appliance never arrived")
        assert "SR-" in reply["text"]
        assert first_synthesis.wait(timeout=2)
        following = say(socket, "Any update on the same parcel?")
        assert following["text"] == reply["text"]
        unstick.set()
        assert struct.unpack("<I", socket.receive_bytes()[:4])[0] == following["turn"]
    with store.connect() as db:
        assert db.execute("SELECT count(*) FROM tickets").fetchone()[0] == 1


def test_voice_unavailable_returns_text_path_and_preserves_session(browser):
    sid = start(browser)
    with browser.websocket_connect(f"/ws/voice/{sid}") as socket:
        assert socket.receive_json()["type"] == "unavailable"
    with browser.websocket_connect(f"/ws/voice/{sid}?fixture=1") as socket:
        socket.receive_json()
        assert "delivery scan" in say(socket, "Track my kitchen appliance", fault="tts_unavailable")["text"].lower()
        assert socket.receive_json()["type"] == "audio_unavailable"
    assert browser.post("/api/turn", json={
        "session_id": sid, "text": "Track my kitchen appliance",
    }).json()["outcome"] == "resolved"


def test_streamed_model_tool_request_is_validated_before_execution(browser, monkeypatch):
    session = cases.identity(start(browser, "priya"))
    args = '{"order_id":"10421"}'

    class Stream:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def __iter__(self):
            return iter([
                SimpleNamespace(type="response.function_call_arguments.delta", delta="{"),
                SimpleNamespace(type="response.output_item.done",
                                item=SimpleNamespace(type="function_call", name="get_order_status", arguments=args)),
            ])

        def get_final_response(self):
            return SimpleNamespace(status="completed")

    class Client(Stream):
        responses = SimpleNamespace(stream=lambda **_: Stream())

    monkeypatch.setattr(providers, "client", Client)
    result = providers.live_turn(session, "Track my running shoes", "voice")
    assert result["tools"][0]["arguments"]["order_id"] == "10421" and result["actor"] == "ai"
    args = '{"order_id":"30641"}'
    fallback = providers.live_turn(session, "Track my running shoes", "voice")
    assert fallback["failure"] == "order_unavailable" and not fallback["tools"]
    args = '{"order_id":'
    known = providers.live_turn(session, "Track my running shoes", "voice")
    assert known["failure"] == "reasoning_unavailable" and not known["tools"]
    ambiguous = providers.live_turn(session, "Where is my order?", "voice")
    assert ambiguous["outcome"] == "unresolved" and not ambiguous["tools"]


def test_reconnect_replaces_stale_workspace_call_without_evicting_new_socket(browser, monkeypatch):
    blocked, release = threading.Event(), threading.Event()
    monkeypatch.setattr(speech, "render", lambda _: (blocked.set(), release.wait(timeout=3), b"\0\0" * 480)[2])
    voice.active_calls.clear()
    sid = start(browser, "priya")
    workspace = cases.identity(sid)["workspace_id"]
    with browser.websocket_connect(f"/ws/voice/{sid}?fixture=1") as first:
        assert first.receive_json()["type"] == "ready"
        first_call = voice.active_calls[workspace]
        say(first, "Track one zero four two one", order="10421")
        assert blocked.wait(timeout=2)
        with browser.websocket_connect(f"/ws/voice/{sid}?fixture=1") as second:
            assert second.receive_json()["type"] == "ready"
            second_call = voice.active_calls[workspace]
            assert second_call is not first_call
            with pytest.raises(Exception):
                first.receive_json()
            assert say(second, "Track one zero four two one", order="10421")["turn"] == 1
            release.set()
            for _ in range(50):
                if first_call.worker.done():
                    break
                time.sleep(0.02)
            assert first_call.worker.done() and voice.active_calls.get(workspace) is second_call
            while (frame := second.receive()).get("bytes"):
                pass
            assert "reply_done" in frame["text"]
            second.send_json({"type": "end"})
            assert second.receive_json()["type"] == "ended"
    assert workspace not in voice.active_calls


def test_live_voice_reconnect_does_not_double_charge_budgets(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "voice-budget.db")
    store.initialize()
    monkeypatch.setattr(limits, "_WINDOWS", OrderedDict())
    monkeypatch.setattr(speech, "warm", lambda: None)
    voice.active_calls.clear()
    voice._recent_sessions.clear()
    monkeypatch.setenv("GEMINI_API_KEY", "fixture-gemini")
    monkeypatch.setenv("SUPPORT_REPLAY_TRANSCRIPTION_PROVIDER", "gemini")
    monkeypatch.setenv("SUPPORT_REPLAY_TTS", "browser")
    monkeypatch.setattr(voice, "store", SimpleNamespace(database_url=lambda: "postgresql://fixture"))

    charges = []
    monkeypatch.setattr(limits, "require", lambda *args: charges.append(args))

    @asynccontextmanager
    async def ready():
        class Upstream:
            async def start(self): pass
            async def audio(self, _pcm): pass
            async def commit(self): pass
            def __aiter__(self): return self
            async def __anext__(self):
                await __import__("asyncio").sleep(5)
                raise StopAsyncIteration
        upstream = Upstream()
        yield upstream, upstream, "gemini", None

    monkeypatch.setattr(transcription, "ready_session", ready)
    with TestClient(app) as client:
        sid1 = start(client, "priya")
        with client.websocket_connect(f"/ws/voice/{sid1}") as first:
            assert first.receive_json()["type"] == "ready"
            with client.websocket_connect(f"/ws/voice/{sid1}") as reconnected:
                assert reconnected.receive_json()["type"] == "ready"
                with pytest.raises(Exception):
                    first.receive_json()
                reconnected.send_json({"type": "end"})
                assert reconnected.receive_json()["type"] == "ended"
        assert [c[0] for c in charges] == ["live_voice", "voice_calls"]
        with client.websocket_connect(f"/ws/voice/{sid1}") as post_close_reconnect:
            assert post_close_reconnect.receive_json()["type"] == "ready"
            post_close_reconnect.send_json({"type": "end"})
            assert post_close_reconnect.receive_json()["type"] == "ended"
        assert [c[0] for c in charges] == ["live_voice", "voice_calls"]
        sid2 = start(client, "priya")
        with client.websocket_connect(f"/ws/voice/{sid2}") as second_session:
            assert second_session.receive_json()["type"] == "ready"
            second_session.send_json({"type": "end"})
            assert second_session.receive_json()["type"] == "ended"
        assert [c[0] for c in charges] == ["live_voice", "voice_calls", "live_voice", "voice_calls"]
