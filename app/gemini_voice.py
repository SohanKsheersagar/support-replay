"""Adapt Gemini's live transcription events to the browser call engine."""

import base64
import json
import os
import struct
from collections import deque
from contextlib import asynccontextmanager
from urllib.parse import urlencode

from app import hosted

URL = "wss://generativelanguage.googleapis.com/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent"


def resample(pcm):
    """Convert groups of three 24 kHz samples to two 16 kHz samples."""
    return b"".join(struct.pack("<hh", (2 * a + b) // 3, (b + 2 * c) // 3)
                    for a, b, c in struct.iter_unpack("<hhh", pcm))


class Stream:
    def __init__(self, socket):
        self.socket = socket
        self.turn = 0
        self.capturing = False
        self.pending = deque()
        self.buffer = bytearray()

    async def send_input(self, **fields):
        await self.socket.send(json.dumps({"realtimeInput": fields}))

    async def start(self):
        if self.capturing:
            raise ValueError("Previous microphone turn is still open")
        self.turn += 1
        self.capturing = True
        await self.send_input(activityStart={})

    async def audio(self, pcm):
        if self.capturing:
            self.buffer.extend(pcm)
            while len(self.buffer) >= 4800:
                await self.flush(4800)

    async def flush(self, length):
        chunk = resample(self.buffer[:length])
        del self.buffer[:length]
        await self.send_input(audio={"data": base64.b64encode(chunk).decode(), "mimeType": "audio/pcm;rate=16000"})

    async def commit(self):
        if not self.capturing:
            raise ValueError("No microphone turn to commit")
        whole_groups = len(self.buffer) // 6 * 6
        if whole_groups:
            await self.flush(whole_groups)
        self.buffer.clear()
        self.capturing = False
        self.pending.append(self.turn)
        await self.send_input(activityEnd={})

    async def __aiter__(self):
        async for raw in self.socket:
            message = json.loads(raw)
            if "setupComplete" in message:
                yield json.dumps({"type": "session.updated"})
            if "goAway" in message or "error" in message:
                yield json.dumps({"type": "error"})
                return
            response = message.get("serverContent", {})
            preview = response.get("interimInputTranscription", {}).get("text")
            if preview and self.capturing and not self.pending:
                yield json.dumps({"type": "transcription.preview", "turn": self.turn, "text": preview})
            if "inputTranscription" in response and self.pending:
                turn = str(self.pending.popleft())
                text = response["inputTranscription"].get("text", "")
                yield json.dumps({"type": "input_audio_buffer.committed", "item_id": turn})
                yield json.dumps({"type": "conversation.item.input_audio_transcription.completed",
                                  "item_id": turn, "transcript": text})


@asynccontextmanager
async def connect():
    from websockets.asyncio.client import connect as websocket_connect

    query = urlencode({"key": os.environ["GEMINI_API_KEY"]})
    async with websocket_connect(f"{URL}?{query}", open_timeout=8, close_timeout=2, max_size=256_000) as socket:
        await socket.send(json.dumps({"setup": {
            "model": f"models/{hosted.speech_model('gemini')}",
            "generationConfig": {"responseModalities": ["TEXT"]},
            "inputAudioTranscription": {"mode": "VERBATIM"},
            "realtimeInputConfig": {"automaticActivityDetection": {"disabled": True}},
        }}))
        yield Stream(socket)


async def transcribe(pcm):
    async with connect() as stream:
        async for raw in stream:
            event = json.loads(raw)
            kind = event.get("type", "")
            if kind == "session.updated":
                await stream.start()
                await stream.audio(pcm)
                await stream.commit()
            elif kind.endswith(".completed"):
                return event.get("transcript", "").strip()
            elif kind == "error":
                raise ConnectionError("Gemini transcription error")
    raise ConnectionError("Gemini transcription stopped")
