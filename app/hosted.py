"""Select chat and speech providers once through server configuration."""

import os

KEYS = {"gemini": "GEMINI_API_KEY", "groq": "GROQ_API_KEY", "openai": "OPENAI_API_KEY"}
CHAT_MODELS = {"gemini": "gemini-3.1-flash-lite", "groq": "openai/gpt-oss-20b", "openai": "gpt-5.4-mini-2026-03-17"}


def selected(setting, choices):
    explicit = os.getenv(setting, "").strip().lower()
    if explicit:
        return explicit if explicit in choices and os.getenv(KEYS[explicit]) else None
    return next((name for name in choices if os.getenv(KEYS[name])), None)


def provider():
    return selected("SUPPORT_REPLAY_CHAT_PROVIDER", CHAT_MODELS)


def speech_provider():
    return selected("SUPPORT_REPLAY_TRANSCRIPTION_PROVIDER", ("gemini", "openai", "groq"))


def reasoning_model():
    return (os.getenv("SUPPORT_REPLAY_CHAT_MODEL") or os.getenv("SUPPORT_REPLAY_REASONING_MODEL")
            or CHAT_MODELS.get(provider(), CHAT_MODELS["openai"]))


def speech_model(provider=None):
    defaults = {"gemini": "gemini-transcribe-live-1", "openai": "gpt-live-transcribe", "groq": "whisper-large-v3-turbo"}
    configured = speech_provider()
    provider = provider or configured
    override = os.getenv("SUPPORT_REPLAY_TRANSCRIPTION_MODEL") if provider == configured else None
    return override or defaults.get(provider, defaults["openai"])
