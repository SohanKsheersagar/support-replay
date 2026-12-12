"""Transcription transport for the configured hosted speech provider."""

import base64
import json
import os
from contextlib import asynccontextmanager

from app import gemini_voice, groq_voice, hosted

URL = "wss://api.openai.com/v1/realtime?intent=transcription"
BUFFERED_STREAMS = (gemini_voice.Stream, groq_voice.Stream)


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
async def connect():
    if hosted.speech_provider() == "gemini":
        async with gemini_voice.connect() as socket:
            yield socket
        return
    if hosted.speech_provider() == "groq":
        yield groq_voice.Stream()
        return
    from websockets.asyncio.client import connect as websocket_connect

    async with websocket_connect(URL, additional_headers={"Authorization": "Bearer " + os.environ["OPENAI_API_KEY"]},
                                 open_timeout=8, close_timeout=2, max_size=256_000) as socket:
        await socket.send(json.dumps(config()))
        yield socket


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
