import asyncio
import base64
import json
from contextlib import asynccontextmanager
from time import perf_counter

import httpx
import pytest
from fastapi.testclient import TestClient

from app import cases, chat_models, gemini, gemini_voice, hosted, limits, playbooks, providers, speech, store
from app.main import app


@pytest.fixture(autouse=True)
def clear_hosts(monkeypatch):
    for variable in (*hosted.KEYS.values(), "SUPPORT_REPLAY_CHAT_PROVIDER", "SUPPORT_REPLAY_CHAT_MODEL",
                     "SUPPORT_REPLAY_REASONING_MODEL", "SUPPORT_REPLAY_TRANSCRIPTION_PROVIDER"):
        monkeypatch.delenv(variable, raising=False)


def sse(*events):
    return ["data: " + json.dumps(event) for event in events]


def test_chat_provider_and_model_change_without_changing_speech(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "fixture-google")
    monkeypatch.setenv("GROQ_API_KEY", "fixture-groq")
    assert hosted.provider() == hosted.speech_provider() == "gemini"
    monkeypatch.setenv("SUPPORT_REPLAY_CHAT_PROVIDER", "groq")
    assert hosted.provider() == "groq"
    assert hosted.speech_provider() == "gemini"
    assert hosted.reasoning_model() == "openai/gpt-oss-20b"
    monkeypatch.setenv("SUPPORT_REPLAY_CHAT_MODEL", "another-model")
    assert hosted.reasoning_model() == "another-model"
    monkeypatch.delenv("GROQ_API_KEY")
    assert hosted.provider() is None
    assert not providers.voice_enabled()


def test_gemini_http_request_declares_tools_and_reads_complete_arguments(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "fixture-google")

    def handler(request):
        assert request.headers["x-goog-api-key"] == "fixture-google"
        assert "fixture-google" not in str(request.url)
        body = json.loads(request.content)
        assert body["toolConfig"]["functionCallingConfig"]["mode"] == "ANY"
        declared = body["tools"][0]["functionDeclarations"]
        assert declared[0]["name"] == "get_order_status"
        assert "order_id" in declared[0]["parametersJsonSchema"]["properties"]
        parts = [{"functionCall": {"name": "get_order_status", "args": {"order_id": "10421"}}}]
        return httpx.Response(200, text="\n".join(sse({"candidates": [
            {"finishReason": "STOP", "content": {"parts": parts}},
        ]})))

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        monkeypatch.setattr(gemini, "_client", client)
        result = chat_models.generate("Interpret this request", {"caller": "Track my shoes"}, 500, providers.TOOLS)
    assert result.call == ("get_order_status", {"order_id": "10421"})
    assert result.first_ms >= 0


def test_groq_buffers_streamed_arguments_and_rejects_aborted_or_parallel_calls():
    name = {"index": 0, "function": {"name": "get_order_status", "arguments": '{"order'}}
    field = {"index": 0, "function": {"arguments": '_id":"10421"}'}}
    chunks = sse({"choices": [{"delta": {"tool_calls": [name]}}]},
                 {"choices": [{"delta": {"tool_calls": [field]}, "finish_reason": "tool_calls"}]})
    assert chat_models.read_groq(chunks, perf_counter()).call == ("get_order_status", {"order_id": "10421"})
    with pytest.raises(ValueError, match="did not complete"):
        chat_models.read_groq(chunks[:1], perf_counter())
    with pytest.raises(ValueError, match="Multiple"):
        chat_models.read_groq(sse({"choices": [{"delta": {"tool_calls": [dict(name, index=1)]}}]}), perf_counter())


def test_browser_voice_routes_gemini_partial_and_final_to_shared_engine(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "fixture-google")
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "gemini.db")
    store.initialize()
    monkeypatch.setattr(speech, "warm", lambda: None)
    monkeypatch.setattr(speech, "render", lambda _: b"\0\0" * 480)
    monkeypatch.setattr(providers, "decide", lambda *_args, **_kwargs: {
        "action": "tracking", "order_id": "10421", "model_first_ms": 3,
    })

    class Socket:
        def __init__(self):
            self.queue = asyncio.Queue()
            self.queue.put_nowait({"setupComplete": {}})

        def __aiter__(self):
            return self

        async def __anext__(self):
            return json.dumps(await self.queue.get())

        async def send(self, raw):
            data = json.loads(raw)["realtimeInput"]
            if "audio" in data:
                assert data["audio"]["mimeType"] == "audio/pcm;rate=16000"
                assert len(base64.b64decode(data["audio"]["data"])) == 3200
                self.queue.put_nowait({"serverContent": {"interimInputTranscription": {"text": "Track my"}}})
            if "activityEnd" in data:
                self.queue.put_nowait({"serverContent": {"inputTranscription": {"text": "Track my shoes"}}})

    @asynccontextmanager
    async def connect():
        yield gemini_voice.Stream(Socket())

    monkeypatch.setattr(gemini_voice, "connect", connect)
    with TestClient(app) as browser:
        session = browser.post("/api/sessions", json={"customer_id": "priya"}).json()
        assert session["voice_available"]
        with browser.websocket_connect(f"/ws/voice/{session['session_id']}") as socket:
            assert socket.receive_json()["type"] == "ready"
            socket.send_json({"type": "start", "order_id": "10421"})
            assert socket.receive_json()["type"] == "listening"
            for _ in range(5):
                socket.send_bytes(b"\xff\0" * 480)
            assert socket.receive_json() == {"type": "partial", "turn": 1, "text": "Track my", "replace": True}
            socket.send_json({"type": "commit"})
            assert socket.receive_json()["type"] == "transcribing"
            assert socket.receive_json()["text"] == "Track my shoes"
            assert "4–7 p.m." in socket.receive_json()["text"]
            assert socket.receive_bytes()[4:] == b"\0\0" * 480

            while (frame := socket.receive()).get("bytes"):
                pass
            assert "reply_done" in frame["text"]
            socket.send_json({"type": "end"})
            assert socket.receive_json()["type"] == "ended"


def test_switching_models_requires_a_matching_replay_approval(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "fixture-google")
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "model-approval.db")
    store.initialize()
    session_id = store.create_session("meera", "workspace")
    report = {"mode": "live model with synthetic tools", "provider": "gemini", "model": hosted.reasoning_model(),
              "routing": playbooks.LIVE_ROUTING}
    with store.connect() as db:
        db.execute("INSERT INTO candidates VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (
            "candidate", "workspace", session_id, "baseline-1", "dispute-1", "approved", "{}", json.dumps(report),
        ))
        db.execute("INSERT INTO releases(workspace_id, version) VALUES (?, ?)", ("workspace", "dispute-1"))
        assert playbooks.active(db, "workspace") == "dispute-1"
    monkeypatch.setenv("SUPPORT_REPLAY_CHAT_MODEL", "different-model")
    with store.connect() as db:
        assert playbooks.active(db, "workspace") == "baseline-1"
    assert not playbooks.live_allowed({"workspace_id": "workspace", "skill_version": "dispute-1"})


def test_hosted_replies_can_continue_conversation_without_a_tool(tmp_path, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "fixture-groq")
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "guided-fallback.db")
    store.initialize()
    prompts = []

    def reply(_, packet, *_args):
        prompts.append(packet)
        return gemini.Reply("Glad you're here. How's your day going?", None, 10)

    monkeypatch.setattr(chat_models, "generate", reply)
    with TestClient(app) as browser:
        sid = browser.post("/api/sessions", json={"customer_id": "priya"}).json()["session_id"]
        first = browser.post("/api/turn", json={
            "session_id": sid, "text": "Good to meet you. Call me Sohan.",
        }).json()
        assert first["actor"] == "ai" and first["answer"] == "Glad you're here. How's your day going?"
        assert first["conversation_only"] and not first["tools"]
        browser.post("/api/turn", json={"session_id": sid, "text": "What was my name again?"}).raise_for_status()
        assert prompts[-1]["recent_conversation"][0] == {"role": "user", "text": "Good to meet you. Call me Sohan."}


def test_model_cannot_choose_between_two_explicit_order_numbers(tmp_path, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "fixture-groq")
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "ambiguous.db")
    store.initialize()
    monkeypatch.setattr(chat_models, "generate", lambda *_: gemini.Reply(
        "", ("get_order_status", {"order_id": "10421"}), 10))
    with TestClient(app) as browser:
        sid = browser.post("/api/sessions", json={"customer_id": "priya"}).json()["session_id"]
        answer = browser.post("/api/turn", json={
            "session_id": sid, "text": "Track either 10421 or 10422, I am not sure which",
        }).json()
        assert "Which order" in answer["answer"] and not answer["tools"]


def test_replay_retries_a_transient_rate_limit_before_executing_tools(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "replay-rate-limit.db")
    store.initialize()
    sid = store.create_session("priya", "workspace")
    requests, delays = [], []
    request = httpx.Request("POST", "https://example.test")
    limited = httpx.Response(429, headers={"retry-after": "2", "x-ratelimit-reset-tokens": "3.5s"}, request=request)

    def decide(*_args, interactive):
        assert not interactive
        requests.append(True)
        if len(requests) <= 2:
            limited.raise_for_status()
        return {"action": "tracking", "order_id": "10421"}

    monkeypatch.setattr(providers, "decide", decide)
    monkeypatch.setattr(providers, "sleep", delays.append)
    monkeypatch.setattr(providers, "uniform", lambda low, high: high)
    result = providers.live_turn(cases.identity(sid), "Track running shoes", "chat", retry_rate_limit=True)
    assert len(requests) == 3 and len(delays) == 2
    assert 3.5 <= delays[0] < delays[1] <= 10.0
    assert result["outcome"] == "resolved" and len(store.history(sid)) == 1


def test_rate_limit_and_benchmark_backoff_apply_exponential_jitter(monkeypatch):
    from scripts import voice_latency_report

    request = httpx.Request("POST", "https://example.test")
    limited = httpx.HTTPStatusError("rate limited", request=request, response=httpx.Response(429, headers={}, request=request))
    monkeypatch.setattr(providers, "uniform", lambda low, high: low)
    low_0 = providers.rate_limit_delay(limited, attempt=0)
    low_1 = providers.rate_limit_delay(limited, attempt=1)
    monkeypatch.setattr(providers, "uniform", lambda low, high: high)
    high_1 = providers.rate_limit_delay(limited, attempt=1)
    assert low_0 == 10.0 and low_1 == 15.0 and high_1 > low_1

    monkeypatch.setattr(voice_latency_report.random, "uniform", lambda low, high: high)
    assert voice_latency_report.backoff_delay("Transcription is unavailable", 1) == 60.0
    assert voice_latency_report.backoff_delay("Transcription is unavailable", 2) == 120.0
    assert voice_latency_report.backoff_delay("Transcription is unavailable", 10) == 900.0
    monkeypatch.setattr(voice_latency_report.random, "uniform", lambda low, high: low)
    assert voice_latency_report.backoff_delay("Transcription is unavailable", 2) == 60.0

    sessions = [
        {"started": True, "commits": 3, "transcripts": 3, "count": 3, "timeouts": 0, "ws_reconnects": 0, "error": None},
        {"started": True, "commits": 2, "transcripts": 1, "count": 1, "timeouts": 1, "ws_reconnects": 1, "error": "timeout"},
        {"started": False, "commits": 0, "transcripts": 0, "count": 0, "timeouts": 0, "ws_reconnects": 0, "error": "limit"},
    ]
    rel = voice_latency_report.reliability_summary(sessions, complete_count=3, failure_counts={"transcription_unavailable (429)": 1})
    assert rel["session_starts"] == {"successful": 2, "attempted": 3, "rate": 0.667}
    assert rel["transcriptions"] == {"successful": 4, "attempted": 5, "rate": 0.8}
    assert rel["turns"] == {"successful": 4, "attempted": 5, "rate": 0.8}
    assert rel["first_audio"] == {"successful": 3, "attempted": 5, "rate": 0.6}
    assert rel["ws_reconnects"] == {"count": 1, "successful": 0, "rate": 0.0}
    assert rel["mid_call_timeouts"] == 1
    assert rel["provider_failures_by_status"] == {"transcription_unavailable (429)": 1}


def test_support_reply_bounds_timeout_and_budget_reads_env(monkeypatch):
    seen = []
    monkeypatch.setenv("GEMINI_API_KEY", "fixture-key")
    monkeypatch.setenv("SUPPORT_REPLAY_CHAT_PROVIDER", "gemini")
    monkeypatch.setattr(limits, "_WINDOWS", type(limits._WINDOWS)())

    def slow(*_args, **kwargs):
        seen.append(kwargs.get("timeout"))
        raise httpx.ReadTimeout("slow stream")

    monkeypatch.setattr(providers, "model_reply", slow)
    answer = providers.support_reply(
        {"earlier_summary": "", "recent_conversation": [], "order_choices": []},
        "Where is my order?",
        {"answer": "Verified fallback text.", "outcome": "resolved"},
        "tracking",
    )
    assert seen == [3.5] and answer == "Verified fallback text."
    monkeypatch.setenv("SUPPORT_REPLAY_VOICE_CALL_BUDGET", "75")
    assert limits.budget("SUPPORT_REPLAY_VOICE_CALL_BUDGET", 60) == 75
