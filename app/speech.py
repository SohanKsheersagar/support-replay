"""Local Kokoro inference, used from worker threads."""

import re
import threading

RATE = 24000
VOICE = "af_heart"
_lock = threading.Lock()
_pipeline = None


def phrases(text):
    text = re.sub(r"₹([\d,]+(?:\.\d{2})?)", r"\1 rupees", text)
    for sentence in re.split(r"(?<=[!?])\s+|(?<=[.])\s+(?=[A-Z])", text):
        words = sentence.split()
        for index in range(0, len(words), 18):
            yield " ".join(words[index:index + 18])


def render(phrase):
    from kokoro import KPipeline
    import numpy as np

    global _pipeline
    with _lock:
        if _pipeline is None:
            _pipeline = KPipeline(lang_code="a", repo_id="hexgrad/Kokoro-82M")
        samples = [audio.cpu().numpy() for _, _, audio in _pipeline(phrase, voice=VOICE)]
        if not samples:
            raise RuntimeError("No audio generated")
        return (np.concatenate(samples).clip(-1, 1) * 32767).astype("<i2").tobytes()


def warm():
    render("Hello. How can I help?")
