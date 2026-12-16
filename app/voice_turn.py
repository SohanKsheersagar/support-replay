"""Turn execution, timing and interruption-safe audio output."""

import asyncio
import struct
from time import perf_counter

from app import cases, conversation, hosted, playbooks, providers, speech, store, turns

REASONING_TIMEOUT_SECONDS = 6
SYNTHESIS_TIMEOUT_SECONDS = 12


class FirstPhrase:
    def __init__(self):
        self.loop = asyncio.get_running_loop()
        self.closed = False
        self.phrase = None
        self.task = None
        self.started = None

    def prepare(self, text, *, complete):
        if not self.closed and self.task is None:
            self.loop.call_soon_threadsafe(self.start, text, complete)

    def start(self, text, complete):
        if self.closed or self.task is not None:
            return
        phrases = speech.phrases(conversation.plain_reply(text))
        first = next(phrases, None)
        if not first or len(first) > 160 or (not complete and next(phrases, None) is None):
            return
        self.phrase = first
        self.started = perf_counter()
        self.task = asyncio.create_task(asyncio.wait_for(asyncio.to_thread(speech.render, first),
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
    if name in {"first_audible", "interruption_stop"} and isinstance(value, (int, float)) and 0 <= value <= 60000:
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
    if not call.fixture:
        try:
            proposal = await asyncio.wait_for(asyncio.to_thread(providers.decide, call.session, text, order_id,
                                                                **preview_options),
                                              REASONING_TIMEOUT_SECONDS)
            timing["model_first_ms"] = proposal["model_first_ms"]
        except Exception as error:
            fault = "reasoning_unavailable"
            provider_failure = providers.failure_reason(error)
        finally:
            timing["reasoning_ms"] = round((perf_counter() - started) * 1000, 1)
    tool_start = perf_counter()
    if proposal:
        outcome = await asyncio.to_thread(providers.execute, call.session, text, "voice", proposal, **preview_options)
    else:
        policy = playbooks.policy(call.session["skill_version"]) if call.fixture else None
        outcome = await asyncio.to_thread(turns.run, call.session["id"], text, "voice", order_id=order_id,
                                          fault=fault, playbook_policy=policy, provider_failure=provider_failure,
                                          actor="guided" if call.fixture else "ai")
    timing["tool_ms"] = round((perf_counter() - tool_start) * 1000, 1)
    timing["tool_backed"] = bool(outcome["tools"])
    if turn != call.generation:
        return
    timing["reply_ready_ms"] = round((perf_counter() - committed) * 1000, 1)
    await call.send("reply", turn=turn, text=outcome["answer"], tool_backed=timing["tool_backed"],
                    handoff=bool(outcome.get("ticket")), review_order_id=outcome.get("review_order_id"),
                    condition_prompt=outcome.get("condition_prompt"),
                    spoken_text=speech.spoken_text(outcome["answer"]) if speech.uses_browser() and fault != "tts_unavailable" else None)
    await speak(call, turn, outcome["answer"], timing, committed, fault, preview)


async def speak(call, turn, text, timing, committed, fault, preview=None):
    try:
        if speech.uses_browser() and fault != "tts_unavailable":
            await call.send("reply_done", turn=turn, timing=timing)
            return
        for index, phrase in enumerate(speech.phrases(text)):
            if fault == "tts_unavailable":
                raise RuntimeError("Fixture synthesis unavailable")
            if index == 0 and preview and preview.phrase == phrase:
                timing["first_synthesis_started_ms"] = round((preview.started - committed) * 1000, 1)
                audio = await preview.task
            else:
                if index == 0 and preview:
                    preview.close()
                audio = await asyncio.wait_for(asyncio.to_thread(speech.render, phrase), SYNTHESIS_TIMEOUT_SECONDS)
            if turn != call.generation:
                return
            if "first_tts_ms" not in timing:
                timing["first_tts_ms"] = round((perf_counter() - committed) * 1000, 1)
            await call.browser.send_bytes(struct.pack("<I", turn) + audio)
        await call.send("reply_done", turn=turn, timing=timing)
    except asyncio.CancelledError:
        raise
    except Exception as error:
        await asyncio.to_thread(record, call.session, "provider_failure",
                                {"failure": "tts_unavailable", "cause": type(error).__name__})
        await call.send("audio_unavailable", turn=turn, reason="Spoken audio is unavailable. You can continue with text.")
    finally:
        await asyncio.shield(asyncio.to_thread(record, call.session, "turn_timing", timing))
