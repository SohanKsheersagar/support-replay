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
TRAILING_MONTH = re.compile(rf"\b(?:{'|'.join(MONTHS)})\.?\s*$")
TRAILING_ABBR = re.compile(r"\b(?:[ap]\.m|mr|mrs|ms|dr|st|vs|etc)\.$", re.I)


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


def complete_first(text, *, complete):
    items = list(phrases(text))
    if not items:
        return None
    first = items[0]
    if complete or len(items) > 1:
        return first
    stripped = text.rstrip()
    if stripped.endswith(("!", "?")) or (stripped.endswith(".") and not TRAILING_ABBR.search(stripped)):
        return first
    if len(first.split()) == WORDS_PER_PHRASE and text[-1:].isspace() and not TRAILING_MONTH.search(text):
        return first
    return None


def render(phrase):
    import numpy as np
    import torch
    from kokoro import KPipeline

    global _pipeline
    with _lock:
        if _pipeline is None:
            if threads := os.getenv("SUPPORT_REPLAY_KOKORO_THREADS"):
                torch.set_num_threads(max(1, int(threads)))
            _pipeline = KPipeline(lang_code="a", repo_id="hexgrad/Kokoro-82M")
        with torch.inference_mode():
            samples = [audio.cpu().numpy() for _, _, audio in _pipeline(phrase, voice=VOICE)]
        if not samples:
            raise RuntimeError("No audio generated")
        return (np.concatenate(samples).clip(-1, 1) * 32767).astype("<i2").tobytes()


def warm():
    render("Hello. How can I help?")
