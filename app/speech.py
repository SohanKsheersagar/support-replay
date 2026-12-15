"""Local Kokoro inference, used from worker threads."""

import os
import re
import threading
from calendar import month_abbr, month_name

RATE = 24000
VOICE = "af_heart"
WORDS_PER_PHRASE = 10
_lock = threading.Lock()
_pipeline = None
MONTHS = {short: full for short, full in zip(month_abbr[1:], month_name[1:]) if short != full}
MONTHS["Sept"] = "September"
ABBREVIATED_DATE = re.compile(rf"\b({'|'.join(MONTHS)})\.?(?=\s+\d{{1,2}}(?:st|nd|rd|th)?\b)")


def uses_browser():
    return os.getenv("SUPPORT_REPLAY_TTS") == "browser"


def spoken_text(text):
    text = re.sub(r"₹([\d,]+(?:\.\d{2})?)", r"\1 rupees", text)
    text = ABBREVIATED_DATE.sub(lambda match: MONTHS[match[1]], text)
    return re.sub(r"\b(order )([0-9]{5})\b", lambda match: match[1] + " ".join(match[2]), text, flags=re.I)


def phrases(text):
    for sentence in re.split(r"(?<=[!?])\s+|(?<=[.])\s+(?=[A-Z])", spoken_text(text)):
        words = sentence.split()
        for index in range(0, len(words), WORDS_PER_PHRASE):
            yield " ".join(words[index:index + WORDS_PER_PHRASE])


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
