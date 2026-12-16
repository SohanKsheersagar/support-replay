"""Turn execution, timing and interruption-safe audio output."""

import asyncio
import struct
from time import perf_counter

from app import cases, conversation, hosted, playbooks, providers, speech, store, turns

REASONING_TIMEOUT_SECONDS = 6
SYNTHESIS_TIMEOUT_SECONDS = 12


def render_timed(phrase):
    return speech.render(phrase), perf_counter()


class FirstPhrase:
    def __init__(self):
        self.loop = asyncio.get_running_loop()
        self.closed = False
        self.phrase = None
        self.task = None
        self.started = None
        self.reply_token_at = None
        self.validator = None

    def set_validator(self, validator):
        self.validator = validator

    def prepare(self, text, *, complete):
        if not complete and self.reply_token_at is None:
            self.reply_token_at = perf_counter()
        if not self.closed and self.task is None:
            self.loop.call_soon_threadsafe(self.start, text, complete)

    def start(self, text, complete):
        if self.closed or self.task is not None:
            return
        plain = conversation.plain_reply(text)
        first = speech.complete_first(plain, complete=complete)
        if not first or len(first) > 160:
            return
        if not complete and self.validator and not self.validator(plain):
            return
        self.phrase = first
        self.started = perf_counter()
        self.task = asyncio.create_task(asyncio.wait_for(asyncio.to_thread(render_timed, first),
                                                        SYNTHESIS_TIMEOUT_SECONDS))

    def close(self):
        self.closed = True
        if self.task is not None and not self.task.cancel():
            if not self.task.cancelled():
                self.task.exception()


def record(session, kind, detail):
    with store.connect() as db:
        cases.record(db, session, None, kind, "voice", "system", detail, cases.now())


def measure(session, message, fixture):
    name = message.get("name")
    value = message.get("ms")
    if name in {"first_audible", "chunk_to_playback", "speech_to_transcript", "interruption_stop"} and isinstance(value, (int, float)) and 0 <= value <= 60000:
        record(session, "browser_timing", {"name": name, "ms": round(value, 1), "turn": message.get("turn"),
                                           "tool_backed": message.get("tool_backed") is True, "fixture": fixture})


async def answer(call, turn, order_id, text, committed, fault):
    preview = FirstPhrase() if not call.fixture and hosted.provider() == "gemini" and not speech.uses_browser() else None
    try:
        await run_reply(call, turn, order_id, text, committed, fault, preview)
    finally:
        if preview:
            preview.close()


async def run_reply(call, turn, order_id, text, committed, fault, preview):
    started = perf_counter()
    timing = {"transcription_ms": round((started - committed) * 1000, 1), "fixture": call.fixture, "turn": turn}
    preview_options = {"preview": preview.prepare} if preview else {}
    proposal = None
    provider_failure = None
    token_at = None
    if not call.fixture:
        try:
            proposal = await asyncio.wait_for(asyncio.to_thread(providers.decide, call.session, text, order_id,
                                                                **preview_options),
                                              REASONING_TIMEOUT_SECONDS)
            timing["model_first_ms"] = proposal["model_first_ms"]
            if proposal.get("model_first_ms") is not None:
                timing["gemini_1_first_token_ms"] = round(proposal["model_first_ms"], 1)
            token_at = proposal.get("model_first_at")
            if token_at is not None:
                timing["transcription_to_first_token_ms"] = round((token_at - started) * 1000, 1)
        except Exception as error:
            fault = "reasoning_unavailable"
            provider_failure = providers.failure_reason(error)
        finally:
            timing["reasoning_ms"] = round((perf_counter() - started) * 1000, 1)
    trace = {}
    if proposal:
        execute_options = {**preview_options, "set_validator": preview.set_validator, "trace": trace} if preview else {"trace": trace}
        outcome = await asyncio.to_thread(providers.execute, call.session, text, "voice", proposal, **execute_options)
    else:
        policy = playbooks.policy(call.session["skill_version"]) if call.fixture else None
        outcome = await asyncio.to_thread(turns.run, call.session["id"], text, "voice", order_id=order_id,
                                          fault=fault, playbook_policy=policy, provider_failure=provider_failure,
                                          actor="guided" if call.fixture else "ai", trace=trace)
    if "tool_started" in trace and "tool_finished" in trace:
        timing["tool_execution_ms"] = round((trace["tool_finished"] - trace["tool_started"]) * 1000, 1)
        if token_at is not None:
            timing["gemini_1_token_to_tool_ms"] = round((trace["tool_started"] - token_at) * 1000, 1)
    if "reply_first_ms" in trace:
        timing["gemini_2_first_token_ms"] = round(trace["reply_first_ms"], 1)
    timing["tool_backed"] = bool(outcome["tools"])
    if turn != call.generation:
        return
    timing["reply_ready_ms"] = round((perf_counter() - committed) * 1000, 1)
    await call.send("reply", turn=turn, text=outcome["answer"], tool_backed=timing["tool_backed"],
                    handoff=bool(outcome.get("ticket")), review_order_id=outcome.get("review_order_id"),
                    condition_prompt=outcome.get("condition_prompt"),
                    spoken_text=speech.spoken_text(outcome["answer"]) if speech.uses_browser() and fault != "tts_unavailable" else None)
    await speak(call, turn, outcome["answer"], timing, committed, fault, preview, token_at, trace.get("reply_first_at"))


async def speak(call, turn, text, timing, committed, fault, preview=None, token_at=None, reply_token_at=None):
    recorded = False
    try:
        if speech.uses_browser() and fault != "tts_unavailable":
            recorded = True
            await asyncio.to_thread(record, call.session, "turn_timing", timing)
            await call.send("reply_done", turn=turn, timing=timing)
            return
        for index, phrase in enumerate(speech.phrases(text)):
            if fault == "tts_unavailable":
                raise RuntimeError("Fixture synthesis unavailable")
            if index == 0 and preview and preview.phrase == phrase:
                phrase_started = preview.started
                timing["first_synthesis_started_ms"] = round((phrase_started - committed) * 1000, 1)
                audio, tts_finished = await preview.task
            else:
                if index == 0 and preview:
                    preview.close()
                phrase_started = perf_counter() if index == 0 else None
                audio, tts_finished = await asyncio.wait_for(
                    asyncio.to_thread(render_timed, phrase), SYNTHESIS_TIMEOUT_SECONDS)
            if turn != call.generation:
                return
            if "first_tts_ms" not in timing:
                timing["first_tts_ms"] = round((perf_counter() - committed) * 1000, 1)
                timing["kokoro_first_chunk_ms"] = round((tts_finished - phrase_started) * 1000, 1)
                if not call.fixture and token_at is not None:
                    timing["first_token_to_first_phrase_ms"] = round((phrase_started - token_at) * 1000, 1)
                    second_token = reply_token_at or (preview.reply_token_at if preview else None)
                    if second_token is not None:
                        elapsed = round((phrase_started - second_token) * 1000, 1)
                        timing["reply_token_to_first_phrase_ms"] = elapsed
                        timing["gemini_2_token_to_phrase_ms"] = elapsed
            await call.browser.send_bytes(struct.pack("<I", turn) + audio)
        recorded = True
        await asyncio.to_thread(record, call.session, "turn_timing", timing)
        await call.send("reply_done", turn=turn, timing=timing)
    except asyncio.CancelledError:
        raise
    except Exception as error:
        await asyncio.to_thread(record, call.session, "provider_failure",
                                {"failure": "tts_unavailable", "cause": type(error).__name__})
        await call.send("audio_unavailable", turn=turn, reason="Spoken audio is unavailable. You can continue with text.")
    finally:
        if not recorded:
            await asyncio.shield(asyncio.to_thread(record, call.session, "turn_timing", timing))
