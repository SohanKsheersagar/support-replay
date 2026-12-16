"""Turn-based Groq transcription over the existing browser voice channel."""

import asyncio
import io
import json
import os
import wave
from time import monotonic

import httpx

from app import gemini_voice, hosted

URL = "https://api.groq.com/openai/v1/audio/transcriptions"
RATE = 24000
MAX_TURN_BYTES = RATE * 2 * 15
_exhausted_until = 0.0


def quota_exhausted():
    return monotonic() < _exhausted_until


def error_info(error):
    status = getattr(getattr(error, "response", None), "status_code", None)
    if isinstance(status, int):
        return status, f"provider HTTP {status}"
    return None, type(error).__name__


def eligible_fallback(error):
    status, _ = error_info(error)
    return (isinstance(error, (httpx.TimeoutException, httpx.TransportError))
            or (isinstance(status, int) and (status in {408, 429} or status >= 500)))


def mark_exhausted(error):
    global _exhausted_until
    response = getattr(error, "response", None)
    if getattr(response, "status_code", None) != 429:
        return
    try:
        delay = float(response.headers.get("retry-after", "60"))
    except ValueError:
        delay = 60.0
    _exhausted_until = max(_exhausted_until, monotonic() + max(15.0, min(delay, 900.0)))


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
        self.fallback = False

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
            if len(pcm) < RATE // 5:
                text = ""
            elif self.fallback or quota_exhausted():
                if not os.getenv("GEMINI_API_KEY"):
                    yield json.dumps({"type": "conversation.item.input_audio_transcription.failed",
                                      "item_id": item_id, "provider": "groq", "status": 429,
                                      "cause": "groq quota cooldown"})
                    return
                if not self.fallback:
                    self.fallback = True
                    yield json.dumps({"type": "transcription.fallback", "provider": "groq",
                                      "fallback": "gemini", "status": 429, "cause": "groq quota cooldown"})
                try:
                    text = await gemini_voice.transcribe(pcm)
                except Exception as error:
                    status, cause = error_info(error)
                    yield json.dumps({"type": "conversation.item.input_audio_transcription.failed",
                                      "item_id": item_id, "provider": "gemini", "status": status, "cause": cause})
                    return
            else:
                try:
                    text = await transcribe(pcm)
                except Exception as error:
                    status, cause = error_info(error)
                    if status == 429:
                        mark_exhausted(error)
                    if eligible_fallback(error) and os.getenv("GEMINI_API_KEY"):
                        yield json.dumps({"type": "transcription.fallback", "provider": "groq",
                                          "fallback": "gemini", "status": status, "cause": cause})
                        self.fallback = True
                        try:
                            text = await gemini_voice.transcribe(pcm)
                        except Exception as fallback_error:
                            fb_status, fb_cause = error_info(fallback_error)
                            yield json.dumps({"type": "conversation.item.input_audio_transcription.failed",
                                              "item_id": item_id, "provider": "groq", "status": status,
                                              "cause": f"{cause}; fallback failed ({fb_cause})"})
                            return
                    else:
                        yield json.dumps({"type": "conversation.item.input_audio_transcription.failed",
                                          "item_id": item_id, "provider": "groq", "status": status, "cause": cause})
                        return
            yield json.dumps({"type": "conversation.item.input_audio_transcription.completed",
                              "item_id": item_id, "transcript": text})
