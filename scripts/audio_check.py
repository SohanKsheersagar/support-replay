"""Check recorded inputs end to end with live STT, or grade their reference transcripts offline."""

import argparse
import asyncio
import json
import uuid
import wave
from pathlib import Path
from tempfile import TemporaryDirectory

from app import hosted, speech, store, transcription, turns

ROOT = Path(__file__).resolve().parents[1] / "fixtures" / "audio"


def read(clip):
    with wave.open(str(ROOT / clip["file"]), "rb") as source:
        assert (source.getnchannels(), source.getsampwidth(), source.getframerate()) == (1, 2, speech.RATE)
        assert source.getnframes() >= speech.RATE // 2
        return source.readframes(source.getnframes())


async def transcribe(pcm):
    async with asyncio.timeout(25), transcription.connect() as socket:
        async for raw in socket:
            event = json.loads(raw)
            if event["type"] == "session.updated":
                break
            if event["type"] == "error":
                raise RuntimeError(event["error"]["message"])
        await transcription.start(socket)
        for start in range(0, len(pcm), 960):
            await transcription.audio(socket, pcm[start:start + 960])
            await asyncio.sleep(0.020)
        await transcription.commit(socket)
        async for raw in socket:
            event = json.loads(raw)
            if event["type"].endswith(".completed"):
                return event["transcript"]
            if event["type"] == "error" or event["type"].endswith(".failed"):
                raise RuntimeError("Live transcription returned an error")
    raise RuntimeError("No transcript was committed")


async def check(test, live):
    with TemporaryDirectory() as temp:
        reset = store.REPLAY_DB.set(Path(temp) / "audio.db")
        try:
            store.initialize()
            session = store.create_session(test["customer"], uuid.uuid4().hex)
            for clip in test["clips"]:
                pcm = read(clip)
                text = await transcribe(pcm) if live else clip["expected_transcript"]
                result = turns.run(session, text, "voice")
            assert result["outcome"] == test["expected_outcome"], result
            assert result["tools"][0]["arguments"]["order_id"] == test["expected_order_id"], result
            if test["id"] == "background-noise":
                assert "no confirmed delivery estimate" in result["answer"]
        finally:
            store.REPLAY_DB.reset(reset)
    print(f"PASS {test['id']} ({'live audio transcription' if live else 'recording integrity and reference transcript'})")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--case")
    args = parser.parse_args()
    if args.live:
        if not hosted.speech_provider():
            parser.error("--live requires GEMINI_API_KEY or OPENAI_API_KEY for the configured speech provider")
    selected = [test for test in json.loads((ROOT / "manifest.json").read_text())
                if args.case in (None, test["id"])]
    if not selected:
        parser.error("Unknown audio case")
    for test in selected:
        asyncio.run(check(test, args.live))


if __name__ == "__main__":
    main()
