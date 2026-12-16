import asyncio
import json
import threading
from time import perf_counter
from types import SimpleNamespace

import httpx
import pytest

from app import cases, gemini, limits, speech, store, voice_turn


def event(part, finish=None):
    candidate = {"content": {"parts": [part]}}
    if finish:
        candidate["finishReason"] = finish
    return ("data: " + json.dumps({"candidates": [candidate]}) + "\n\n").encode()


@pytest.mark.parametrize("rest", ["It left Hyderabad.", "It will arrive on December 99."])
def test_kokoro_starts_during_gemini_stream_and_speaks_the_approved_reply(tmp_path, monkeypatch, rest):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "preview.db")
    monkeypatch.setenv("GEMINI_API_KEY", "fixture-key")
    monkeypatch.setenv("SUPPORT_REPLAY_CHAT_PROVIDER", "gemini")
    monkeypatch.delenv("SUPPORT_REPLAY_TTS", raising=False)
    monkeypatch.setattr(limits, "_WINDOWS", type(limits._WINDOWS)())
    store.initialize()
    session = cases.identity(store.create_session("arjun", "preview-workspace"))
    opening = "The carrier marked the charger as shipped."
    synthesis_started = threading.Event()
    rendered = []
    delivered = []

    def render(phrase):
        rendered.append(phrase)
        if phrase == opening:
            synthesis_started.set()
        return phrase.encode()

    class Wording(httpx.SyncByteStream):
        def __iter__(self):
            yield event({"text": opening + " It "})
            assert synthesis_started.wait(3)
            assert not delivered
            yield event({"text": rest.removeprefix("It ")}, "STOP")

    def generate(request):
        if json.loads(request.content).get("tools"):
            return httpx.Response(200, content=event({"functionCall": {
                "name": "get_order_status", "args": {"order_id": "20532"},
            }}, "STOP"))
        return httpx.Response(200, stream=Wording())

    async def send(kind, **payload):
        delivered.append((kind, payload))

    async def audio(packet):
        delivered.append(("audio", packet[4:].decode()))

    call = SimpleNamespace(session=session, fixture=False, generation=1, send=send,
                           browser=SimpleNamespace(send_bytes=audio))
    monkeypatch.setattr(speech, "render", render)
    with httpx.Client(transport=httpx.MockTransport(generate)) as client:
        monkeypatch.setattr(gemini, "_client", client)
        asyncio.run(voice_turn.answer(call, 1, None, "Where is my charger?", perf_counter(), None))

    reply = delivered[0][1]["text"]
    assert delivered[0][0] == "reply"
    assert rendered.count(opening) == 1
    assert [text for kind, text in delivered if kind == "audio"] == list(speech.phrases(reply))
    timing = delivered[-1][1]["timing"]
    assert timing["transcription_to_first_token_ms"] >= 0
    assert timing["gemini_1_first_token_ms"] >= 0
    assert timing["gemini_1_token_to_tool_ms"] >= 0
    assert timing["tool_execution_ms"] >= 0
    assert timing["gemini_2_first_token_ms"] >= 0
    assert timing["gemini_2_token_to_phrase_ms"] >= 0
    assert timing["first_token_to_first_phrase_ms"] >= 0
    assert timing["reply_token_to_first_phrase_ms"] >= 0
    assert timing["kokoro_first_chunk_ms"] >= 0
    if "99" in rest:
        assert "99" not in reply and delivered[1][1] != opening
        assert "first_synthesis_started_ms" not in timing
    else:
        assert reply == f"{opening} {rest}"
        assert timing["first_synthesis_started_ms"] < timing["reply_ready_ms"] <= timing["first_tts_ms"]


def test_kokoro_starts_on_complete_first_sentence_and_blocks_unverified_partial(tmp_path, monkeypatch):
    assert speech.complete_first("Your shoes are out for delivery.", complete=False) == "Your shoes are out for delivery."
    assert speech.complete_first("one two three four five six seven eight nine ten ", complete=False) == "one two three four five six seven eight nine ten"
    assert speech.complete_first("Updated at 8:05 a.m.", complete=False) is None
    assert speech.complete_first("one two three four five six seven eight nine Dec ", complete=False) is None

    monkeypatch.setattr(store, "DB_PATH", tmp_path / "early.db")
    monkeypatch.setenv("GEMINI_API_KEY", "fixture-key")
    monkeypatch.setenv("SUPPORT_REPLAY_CHAT_PROVIDER", "gemini")
    monkeypatch.delenv("SUPPORT_REPLAY_TTS", raising=False)
    monkeypatch.setattr(limits, "_WINDOWS", type(limits._WINDOWS)())
    store.initialize()
    session = cases.identity(store.create_session("arjun", "early-workspace"))
    opening = "The carrier marked the charger as shipped."
    bad_opening = "Your refund of 999 rupees is approved."
    synthesis_started = threading.Event()
    rendered, delivered = [], []

    def render(phrase):
        rendered.append(phrase)
        if phrase == opening:
            synthesis_started.set()
        return phrase.encode()

    class CleanStream(httpx.SyncByteStream):
        def __iter__(self):
            yield event({"text": opening})
            assert synthesis_started.wait(3)
            assert not delivered
            yield event({"text": " It left Hyderabad."}, "STOP")

    class RejectedPartialStream(httpx.SyncByteStream):
        def __iter__(self):
            yield event({"text": bad_opening})
            yield event({"text": " It is safe."}, "STOP")

    streams = iter([CleanStream(), RejectedPartialStream()])

    def generate(request):
        if json.loads(request.content).get("tools"):
            return httpx.Response(200, content=event({"functionCall": {
                "name": "get_order_status", "args": {"order_id": "20532"},
            }}, "STOP"))
        return httpx.Response(200, stream=next(streams))

    async def send(kind, **payload):
        delivered.append((kind, payload))

    async def audio(packet):
        delivered.append(("audio", packet[4:].decode()))

    call = SimpleNamespace(session=session, fixture=False, generation=1, send=send,
                           browser=SimpleNamespace(send_bytes=audio))
    monkeypatch.setattr(speech, "render", render)
    with httpx.Client(transport=httpx.MockTransport(generate)) as client:
        monkeypatch.setattr(gemini, "_client", client)
        asyncio.run(voice_turn.answer(call, 1, None, "Where is my charger?", perf_counter(), None))
        assert rendered == [opening, "It left Hyderabad."]
        rendered.clear()
        delivered.clear()
        asyncio.run(voice_turn.answer(call, 1, None, "Where is my charger?", perf_counter(), None))
        assert bad_opening not in rendered
