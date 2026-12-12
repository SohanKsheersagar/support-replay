"""Local acceptance server with a mocked transcriber behind the real browser audio path."""

import asyncio
import base64
import json
from contextlib import asynccontextmanager

from app import providers, transcription
from app.main import app


class RecordedSource:
    def __init__(self):
        self.events = asyncio.Queue()
        self.events.put_nowait({"type": "session.updated"})
        self.audio_bytes = 0
        self.has_signal = False

    def __aiter__(self):
        return self

    async def __anext__(self):
        return json.dumps(await self.events.get())

    async def send(self, raw):
        frame = json.loads(raw)
        if frame["type"] == "input_audio_buffer.append":
            pcm = base64.b64decode(frame["audio"], validate=True)
            assert len(pcm) == 960, "Expected 20 ms of 24 kHz, 16-bit mono PCM"
            self.audio_bytes += len(pcm)
            self.has_signal |= any(pcm)
        if frame["type"] == "input_audio_buffer.commit":
            assert self.audio_bytes >= 4800 and self.has_signal, "The microphone did not send PCM speech frames"
            item = {"item_id": f"audio-{self.audio_bytes}"}
            await self.events.put({"type": "input_audio_buffer.committed", **item})
            await self.events.put({"type": "conversation.item.input_audio_transcription.delta",
                                   "delta": "Please track order ", **item})
            await asyncio.sleep(0.10)
            await self.events.put({"type": "conversation.item.input_audio_transcription.completed",
                                   "transcript": "Please track order one zero four two one.", **item})


@asynccontextmanager
async def source():
    yield RecordedSource()


def tracking(*_args, **_kwargs):
    return {"action": "tracking", "order_id": "10421", "model_first_ms": 0}


transcription.connect = source
providers.live_enabled = lambda: True
providers.voice_enabled = lambda: True
providers.decide = tracking
