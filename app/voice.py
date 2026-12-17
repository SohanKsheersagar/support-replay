"""Browser WebSocket for transcribing speech and streaming local reply audio."""

import asyncio
import json
from collections import OrderedDict, deque
from contextlib import suppress
from time import monotonic, perf_counter

from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect

from app import limits, playbooks, providers, speech, store, transcription
from app.access import require_session
from app.voice_turn import answer, measure, record

router = APIRouter()
active_calls = {}
_recent_sessions = OrderedDict()
MAX_CALL_SECONDS = 180
MAX_FRAME_BYTES = 4800


class Call:
    def __init__(self, browser, session, fixture):
        self.browser = browser
        self.session = session
        self.fixture = fixture
        self.generation = 0
        self.commits = deque()
        self.items = {}
        self.worker = None
        self.deadline = None
        self.sent_bytes = 0
        self.turns = 0
        self.order_id = None
        self._loop_tasks = ()
        self.superseded = False

    def supersede(self):
        self.superseded = True
        self.stop_deadline()
        if self.worker:
            self.worker.cancel()
        for task in self._loop_tasks:
            task.cancel()

    async def send(self, kind, **details):
        await self.browser.send_json({"type": kind, **details})

    async def start_turn(self, order_id):
        self.generation += 1
        self.order_id = order_id
        if self.worker:
            self.worker.cancel()
        self.stop_deadline()
        await self.send("listening", turn=self.generation)

    def stop_deadline(self):
        if self.deadline:
            self.deadline.cancel()
            self.deadline = None

    async def wait_for_transcript(self, turn):
        await asyncio.sleep(10)
        if turn == self.generation:
            await asyncio.to_thread(record, self.session, "provider_failure", {"failure": "transcription_timeout"})
            await self.send("unavailable", reason="Transcription timed out. Continue in chat or retry the call.")

    async def read_browser(self, upstream=None):
        while True:
            frame = await self.browser.receive()
            if frame["type"] == "websocket.disconnect":
                return
            pcm = frame.get("bytes")
            if pcm is not None:
                self.sent_bytes += len(pcm)
                if len(pcm) > MAX_FRAME_BYTES or len(pcm) % 2 or self.sent_bytes > MAX_CALL_SECONDS * 48000:
                    await self.browser.close(code=1009)
                    return
                if upstream:
                    await transcription.audio(upstream, pcm)
                continue
            try:
                raw = frame.get("text") or "{}"
                if len(raw) > 4096:
                    raise ValueError
                message = json.loads(raw)
                if not isinstance(message, dict):
                    raise ValueError
            except ValueError:
                await self.browser.close(code=1003)
                return
            kind = message.get("type")
            if kind == "end":
                await self.send("ended")
                return
            if kind == "start":
                selected = message.get("order_id")
                await self.start_turn(selected if isinstance(selected, str) and selected.isdecimal() and len(selected) == 5 else None)
                if upstream:
                    await transcription.start(upstream)
            elif kind == "commit" and self.generation > 0:
                self.turns += 1
                if self.turns > 30:
                    await self.send("unavailable", reason="Demo call limit reached. Start a new call or use chat.")
                    return
                committed = (self.generation, self.order_id, perf_counter())
                await self.send("transcribing", turn=self.generation)
                if upstream:
                    self.commits.append(committed)
                    self.stop_deadline()
                    self.deadline = asyncio.create_task(self.wait_for_transcript(self.generation))
                    await transcription.commit(upstream)
                elif self.fixture and isinstance(message.get("fixture_text"), str):
                    await self.submit(message["fixture_text"], committed, message.get("fault"))
            elif kind == "measurement":
                await asyncio.to_thread(measure, self.session, message, self.fixture)

    async def read_provider(self, upstream):
        async for raw in upstream:
            event = json.loads(raw)
            kind = event.get("type", "")
            item_id = event.get("item_id")
            if kind == "transcription.preview" and event["turn"] == self.generation:
                await self.send("partial", turn=self.generation, text=event["text"], replace=True)
            elif kind == "input_audio_buffer.committed" and self.commits:
                self.items[item_id] = self.commits.popleft()
            elif kind.endswith(".delta") and item_id in self.items and self.items[item_id][0] == self.generation:
                await self.send("partial", turn=self.generation, text=event.get("delta", ""))
            elif kind.endswith(".completed") and item_id in self.items:
                await self.submit(event.get("transcript", ""), self.items.pop(item_id))
            elif kind == "transcription.fallback":
                detail = {"failure": "transcription_fallback", "provider": event.get("provider"),
                          "fallback": event.get("fallback"), "status": event.get("status"), "cause": event.get("cause")}
                await asyncio.to_thread(record, self.session, "provider_failure", detail)
            elif kind == "error" or kind.endswith(".failed"):
                detail = {k: event[k] for k in ("provider", "status", "cause") if event.get(k) is not None}
                await asyncio.to_thread(record, self.session, "provider_failure",
                                        {"failure": "transcription_unavailable", **detail})
                await self.send("unavailable", reason="Transcription is unavailable. Continue this session in chat.")
                return
        await self.send("unavailable", reason="The transcription connection closed. Retry or continue in chat.")

    async def submit(self, text, committed, fault=None):
        turn, order_id, started = committed
        if turn != self.generation:
            return
        self.stop_deadline()
        text = text.strip()[:1000]
        if not text:
            await self.send("ready", mode="No speech recognized. Try push-to-talk.")
            return
        await self.send("transcript", turn=turn, text=text)
        self.worker = asyncio.create_task(answer(self, turn, order_id, text, started, fault))

    async def live(self):
        async with transcription.ready_session() as (upstream, events, provider, fallback):
            if fallback:
                await asyncio.to_thread(record, self.session, "provider_failure",
                                        {"failure": "transcription_fallback", "fallback": provider, **fallback})
            playback = "browser voice" if speech.uses_browser() else "Kokoro"
            await self.send("ready", mode=f"{provider} transcription · {playback}")
            tasks = [asyncio.create_task(self.read_browser(upstream)), asyncio.create_task(self.read_provider(events))]
            self._loop_tasks = tasks
            try:
                done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    if not (self.superseded and task.cancelled()):
                        task.result()
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)


@router.websocket("/ws/voice/{session_id}")
async def voice(browser: WebSocket, session_id: str):
    fixture = providers.voice_fixtures() and browser.query_params.get("fixture") == "1"
    origin = browser.headers.get("origin")
    if origin and origin.split("://", 1)[-1].lower() != browser.headers.get("host", "").lower():
        await browser.close(code=1008)
        return
    try:
        session = await asyncio.to_thread(require_session, session_id, browser.cookies.get("demo_workspace"))
    except HTTPException:
        await browser.close(code=1008)
        return
    await browser.accept()
    workspace = session["workspace_id"]
    live_ready = (providers.voice_enabled() and await asyncio.to_thread(playbooks.live_allowed, session))
    previous = active_calls.get(workspace)
    if (not fixture and not live_ready) or (previous is None and len(active_calls) >= 4):
        await browser.send_json({"type": "unavailable", "reason": "Voice is unavailable. Use chat or guided support."})
        await browser.close()
        return
    now = monotonic()
    while _recent_sessions and next(iter(_recent_sessions.values())) <= now:
        _recent_sessions.popitem(last=False)
    if not fixture and session_id not in _recent_sessions:
        try:
            limits.require("live_voice", browser.client.host if browser.client else "unknown", 5)
            if store.database_url():
                await asyncio.to_thread(limits.require, "voice_calls", "deployment",
                                        limits.budget("SUPPORT_REPLAY_VOICE_CALL_BUDGET", 60), 3600)
        except (HTTPException, *store.DATABASE_ERRORS):
            await browser.send_json({"type": "unavailable", "reason": "Demo call limit reached. Continue in chat."})
            await browser.close()
            return
        _recent_sessions[session_id] = now + MAX_CALL_SECONDS
        if len(_recent_sessions) > 512:
            _recent_sessions.popitem(last=False)
    call = Call(browser, session, fixture)
    active_calls[workspace] = call
    if previous is not None:
        previous.supersede()
        with suppress(RuntimeError, WebSocketDisconnect):
            await previous.browser.close(code=1012)
        await asyncio.sleep(0)
    try:
        async with asyncio.timeout(MAX_CALL_SECONDS):
            if fixture:
                await call.send("ready", mode="Deterministic voice fixture")
                await call.read_browser()
            else:
                await call.live()
    except WebSocketDisconnect:
        pass
    except TimeoutError:
        with suppress(RuntimeError, WebSocketDisconnect):
            await call.send("unavailable", reason="The 3-minute demo call ended. Continue in chat or start a new call.")
    except Exception as error:
        transcription.logger.warning("Voice connection stopped (%s)", type(error).__name__)
        with suppress(RuntimeError, WebSocketDisconnect):
            await call.send("unavailable", reason="Voice disconnected. Continue in chat or retry the call.")
    finally:
        if active_calls.get(workspace) is call:
            active_calls.pop(workspace, None)
        call.stop_deadline()
        if call.worker:
            call.worker.cancel()
            await asyncio.gather(call.worker, return_exceptions=True)
        with suppress(RuntimeError, WebSocketDisconnect):
            await browser.close()
