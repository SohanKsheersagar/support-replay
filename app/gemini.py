"""Gemini API transport. Tool arguments remain untrusted until backend validation."""

import json
import os
from dataclasses import dataclass
from time import perf_counter

import httpx

ROOT = "https://generativelanguage.googleapis.com/v1beta/models"
_client = httpx.Client(timeout=httpx.Timeout(8.0, connect=2.0), limits=httpx.Limits(keepalive_expiry=20))


@dataclass
class Reply:
    text: str
    call: tuple[str, dict] | None
    first_ms: float | None
    first_at: float | None = None


class IncompleteReply(ValueError):
    def __init__(self, finish_reason):
        super().__init__("Gemini stream did not complete normally")
        self.finish_reason = finish_reason


def generate(model, instructions, messages, max_tokens, tools=(), *, preview=None, timeout=None):
    headers = {"x-goog-api-key": os.environ["GEMINI_API_KEY"]}
    body = {
        "systemInstruction": {"parts": [{"text": instructions}]},
        "contents": [{"role": "model" if message["role"] == "assistant" else "user",
                      "parts": [{"text": message["content"]}]} for message in messages],
        "generationConfig": {"maxOutputTokens": max_tokens, "temperature": 0},
    }
    if tools:
        body["toolConfig"] = {"functionCallingConfig": {"mode": "ANY"}}
        body["tools"] = [{"functionDeclarations": [
            {"name": tool["name"], "description": tool["description"], "parametersJsonSchema": tool["parameters"]}
            for tool in tools
        ]}]
    started = perf_counter()
    options = {"timeout": httpx.Timeout(timeout, connect=1.5)} if timeout is not None else {}
    with _client.stream("POST", f"{ROOT}/{model}:streamGenerateContent", params={"alt": "sse"},
                        headers=headers, json=body, **options) as response:
        response.raise_for_status()
        return read_stream(response.iter_lines(), started, preview=preview)


def read_stream(lines, started, *, preview=None):
    first_ms = first_at = finish = call = None
    text = []
    for line in lines:
        if not line.startswith("data:"):
            continue
        packet = json.loads(line.removeprefix("data:"))
        for candidate in packet.get("candidates", []):
            finish = candidate.get("finishReason") or finish
            for part in candidate.get("content", {}).get("parts", []):
                if part.get("thought"):
                    continue
                if first_ms is None:
                    first_at = perf_counter()
                    first_ms = (first_at - started) * 1000
                if "functionCall" in part:
                    if call is not None:
                        raise ValueError("Multiple model tool calls")
                    fn = part["functionCall"]
                    call = (fn["name"], fn.get("args", {}))
                    if (preview and call[0] == "conversational_reply" and isinstance(call[1], dict)
                            and isinstance(call[1].get("text"), str)):
                        preview(call[1]["text"], complete=True)
                elif part.get("text"):
                    text.append(part["text"])
                    if preview:
                        preview("".join(text), complete=False)
    if finish != "STOP":
        raise IncompleteReply(finish)
    return Reply("".join(text), call, first_ms, first_at)
