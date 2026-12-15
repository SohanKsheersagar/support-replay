"""Turn execution, timing and interruption-safe audio output."""

import asyncio
import struct
from time import perf_counter

from app import cases, playbooks, providers, speech, store, turns

REASONING_TIMEOUT_SECONDS = 6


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
    started = perf_counter()
    timing = {"transcription_ms": round((started - committed) * 1000, 1), "fixture": call.fixture, "turn": turn}
    proposal = None
    provider_failure = None
    if not call.fixture:
        try:
            proposal = await asyncio.wait_for(asyncio.to_thread(providers.decide, call.session, text, order_id),
                                              REASONING_TIMEOUT_SECONDS)
            timing["model_first_ms"] = proposal["model_first_ms"]
        except Exception as error:
            fault = "reasoning_unavailable"
            provider_failure = providers.failure_reason(error)
        finally:
            timing["reasoning_ms"] = round((perf_counter() - started) * 1000, 1)
    tool_start = perf_counter()
    if proposal:
        outcome = await asyncio.to_thread(providers.execute, call.session, text, "voice", proposal)
    else:
        policy = playbooks.policy(call.session["skill_version"]) if call.fixture else None
        outcome = await asyncio.to_thread(turns.run, call.session["id"], text, "voice", order_id=order_id,
                                          fault=fault, playbook_policy=policy, provider_failure=provider_failure,
                                          actor="guided" if call.fixture else "ai")
    timing["tool_ms"] = round((perf_counter() - tool_start) * 1000, 1)
    timing["tool_backed"] = bool(outcome["tools"])
    if turn != call.generation:
        return
    await call.send("reply", turn=turn, text=outcome["answer"], tool_backed=timing["tool_backed"],
                    handoff=bool(outcome.get("ticket")), review_order_id=outcome.get("review_order_id"),
                    condition_prompt=outcome.get("condition_prompt"),
                    spoken_text=speech.spoken_text(outcome["answer"]) if speech.uses_browser() and fault != "tts_unavailable" else None)
    await speak(call, turn, outcome["answer"], timing, committed, fault)


async def speak(call, turn, text, timing, committed, fault):
    try:
        if speech.uses_browser() and fault != "tts_unavailable":
            await call.send("reply_done", turn=turn, timing=timing)
            return
        for phrase in speech.phrases(text):
            if fault == "tts_unavailable":
                raise RuntimeError("Fixture synthesis unavailable")
            audio = await asyncio.wait_for(asyncio.to_thread(speech.render, phrase), 12)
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
