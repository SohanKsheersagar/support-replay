"""Turn-based Groq transcription over the existing browser voice channel."""

import asyncio
import io
import json
import os
import wave

import httpx

from app import hosted

URL = "https://api.groq.com/openai/v1/audio/transcriptions"
RATE = 24000
MAX_TURN_BYTES = RATE * 2 * 15


def wav(pcm):
    output = io.BytesIO()
    with wave.open(output, "wb") as audio:
        audio.setparams((1, 2, RATE, 0, "NONE", "PCM"))
        audio.writeframes(pcm)
    return output.getvalue()


async def transcribe(pcm):
    async with httpx.AsyncClient(timeout=8) as client:
        response = await client.post(
            URL,
            headers={"Authorization": f"Bearer {os.environ['GROQ_API_KEY']}"},
            data={
                "model": hosted.speech_model("groq"),
                "language": "en",
                "prompt": "English customer support about parcels. Write five-digit order numbers as consecutive digits.",
                "response_format": "json",
                "temperature": "0",
            },
            files={"file": ("utterance.wav", wav(pcm), "audio/wav")},
        )
        response.raise_for_status()
        return response.json()["text"].strip()


class Stream:
    def __init__(self):
        self.buffer = None
        self.turn = 0
        self.pending = asyncio.Queue(maxsize=2)

    async def start(self):
        if self.buffer is not None:
            raise ValueError("Previous microphone turn is still open")
        self.buffer = bytearray()

    async def audio(self, pcm):
        if self.buffer is not None:
            if len(self.buffer) + len(pcm) > MAX_TURN_BYTES:
                raise ValueError("Microphone turn exceeds the demo limit")
            self.buffer.extend(pcm)

    async def commit(self):
        if self.buffer is None:
            raise ValueError("No microphone turn to commit")
        self.turn += 1
        self.pending.put_nowait((str(self.turn), bytes(self.buffer)))
        self.buffer = None

    async def __aiter__(self):
        yield json.dumps({"type": "session.updated"})
        while True:
            item_id, pcm = await self.pending.get()
            yield json.dumps({"type": "input_audio_buffer.committed", "item_id": item_id})
            try:
                text = await transcribe(pcm) if len(pcm) >= RATE // 5 else ""
            except (httpx.HTTPError, ValueError, KeyError):
                yield json.dumps({"type": "conversation.item.input_audio_transcription.failed", "item_id": item_id})
                return
            yield json.dumps({"type": "conversation.item.input_audio_transcription.completed",
                              "item_id": item_id, "transcript": text})
