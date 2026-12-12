"""24 kHz PCM transport for the OpenAI Realtime transcription endpoint."""

import base64
import json
import os
from contextlib import asynccontextmanager

URL = "wss://api.openai.com/v1/realtime?intent=transcription"


def config():
    return {
        "type": "session.update",
        "session": {"type": "transcription", "audio": {"input": {
            "format": {"type": "audio/pcm", "rate": 24000},
            "transcription": {"model": os.getenv("SUPPORT_REPLAY_TRANSCRIPTION_MODEL", "gpt-live-transcribe")},
            "turn_detection": None,
            "noise_reduction": {"type": "near_field"},
        }}},
    }


@asynccontextmanager
async def connect():
    from websockets.asyncio.client import connect as websocket_connect

    async with websocket_connect(URL, additional_headers={"Authorization": "Bearer " + os.environ["OPENAI_API_KEY"]},
                                 open_timeout=8, close_timeout=2, max_size=256_000) as socket:
        await socket.send(json.dumps(config()))
        yield socket


async def audio(socket, pcm):
    await socket.send(json.dumps({"type": "input_audio_buffer.append", "audio": base64.b64encode(pcm).decode()}))


async def commit(socket):
    await socket.send('{"type":"input_audio_buffer.commit"}')
