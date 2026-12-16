"""Transcription transport for the configured hosted speech provider."""

import asyncio
import base64
import json
import logging
import os
from contextlib import AsyncExitStack, asynccontextmanager

from app import gemini_voice, groq_voice, hosted

URL = "wss://api.openai.com/v1/realtime?intent=transcription"
BUFFERED_STREAMS = (gemini_voice.Stream, groq_voice.Stream)
logger = logging.getLogger("uvicorn.error")


def config():
    return {
        "type": "session.update",
        "session": {"type": "transcription", "audio": {"input": {
            "format": {"type": "audio/pcm", "rate": 24000},
            "transcription": {"model": hosted.speech_model()},
            "turn_detection": None,
            "noise_reduction": {"type": "near_field"},
        }}},
    }


@asynccontextmanager
async def connect(provider=None):
    provider = provider or hosted.speech_provider()
    if provider == "gemini":
        async with gemini_voice.connect() as socket:
            yield socket
        return
    if provider == "groq":
        yield groq_voice.Stream()
        return
    from websockets.asyncio.client import connect as websocket_connect

    async with websocket_connect(URL, additional_headers={"Authorization": "Bearer " + os.environ["OPENAI_API_KEY"]},
                                 open_timeout=8, close_timeout=2, max_size=256_000) as socket:
        await socket.send(json.dumps(config()))
        yield socket


@asynccontextmanager
async def ready_session():
    primary = hosted.speech_provider()
    choices = [primary]
    if primary == "groq" and os.getenv("GEMINI_API_KEY"):
        choices.append("gemini")
    elif primary != "groq" and os.getenv("GROQ_API_KEY"):
        choices.append("groq")
    fallback_detail = None
    async with AsyncExitStack() as active:
        for provider in choices:
            if provider == "groq" and groq_voice.quota_exhausted():
                fallback_detail = {"provider": "groq", "status": 429, "cause": "groq quota cooldown"}
                continue
            try:
                async with AsyncExitStack() as attempt, asyncio.timeout(8):
                    upstream = await attempt.enter_async_context(connect() if provider == primary else connect(provider))
                    events = aiter(upstream)
                    async for raw in events:
                        kind = json.loads(raw).get("type", "")
                        if kind == "session.updated":
                            break
                        if kind == "error" or kind.endswith(".failed"):
                            raise ValueError("Transcription setup was rejected")
                    else:
                        raise ConnectionError("Transcription stopped before setup completed")
                    active.push_async_callback(attempt.pop_all().aclose)
            except Exception as error:
                status = getattr(getattr(error, "response", None), "status_code", None)
                fallback_detail = {"provider": provider, "status": status if isinstance(status, int) else None,
                                   "cause": type(error).__name__}
                logger.warning("Voice setup failed for %s (%s%s)", provider, type(error).__name__,
                               f", HTTP {status}" if isinstance(status, int) else "")
                continue
            if provider != primary:
                logger.info("Voice setup switched from %s to %s", primary, provider)
            yield upstream, events, provider, (fallback_detail if provider != primary else None)
            return
    raise ConnectionError("Transcription setup failed")


async def start(socket):
    if isinstance(socket, BUFFERED_STREAMS):
        await socket.start()


async def audio(socket, pcm):
    if isinstance(socket, BUFFERED_STREAMS):
        await socket.audio(pcm)
        return
    await socket.send(json.dumps({"type": "input_audio_buffer.append", "audio": base64.b64encode(pcm).decode()}))


async def commit(socket):
    if isinstance(socket, BUFFERED_STREAMS):
        await socket.commit()
        return
    await socket.send('{"type":"input_audio_buffer.commit"}')
