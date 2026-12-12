"""Generate clearly labeled synthetic caller clips using local Kokoro."""

import json
import random
import wave
from array import array
from pathlib import Path

from app import speech

ROOT = Path(__file__).resolve().parents[1] / "fixtures" / "audio"


def main():
    cases = json.loads((ROOT / "manifest.json").read_text())
    noise = random.Random(724)
    for case in cases:
        for clip in case["clips"]:
            pcm = speech.render(clip["expected_transcript"])
            if case["id"] == "background-noise":
                samples = array("h", pcm)
                noise_sample = 0
                for index, sample in enumerate(samples):
                    noise_sample = 0.84 * noise_sample + noise.uniform(-1800, 1800)
                    samples[index] = max(-32768, min(32767, int(sample + noise_sample)))
                pcm = samples.tobytes()
            with wave.open(str(ROOT / clip["file"]), "wb") as output:
                output.setparams((1, 2, speech.RATE, 0, "NONE", "PCM"))
                output.writeframes(pcm + b"\0\0" * (speech.RATE // 3))


if __name__ == "__main__":
    main()
