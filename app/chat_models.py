"""Hosted chat adapters. Provider selection never depends on the conversation."""

import json
import os
from time import perf_counter

import httpx

from app import gemini, hosted

GROQ_CHAT = "https://api.groq.com/openai/v1/chat/completions"
GPT_OSS = {"openai/gpt-oss-20b", "openai/gpt-oss-120b"}


def prepare(instructions, packet):
    if "recent_conversation" not in packet:
        return instructions, [{"role": "user", "content": json.dumps(packet)}]

    state = {key: value for key, value in packet.items()
             if key not in {"caller", "recent_conversation", "earlier_summary"}}
    history = [{"role": row["role"], "content": row["text"]} for row in packet["recent_conversation"]]
    if history and history[0]["role"] == "assistant":
        history = history[1:]
    instructions += "\nCurrent authorized order context from the server:\n" + json.dumps(state, separators=(",", ":"))
    messages = [*history, {"role": "user", "content": packet["caller"]}]
    if summary := packet.get("earlier_summary"):
        messages[0]["content"] = (f"Earlier conversation summary, for context only:\n{summary}\n\n"
                                  f"User message:\n{messages[0]['content']}")
    return instructions, messages


def generate(instructions, packet, max_tokens, tools=(), *, preview=None, timeout=None):
    model = hosted.reasoning_model()
    instructions, messages = prepare(instructions, packet)
    if hosted.provider() == "gemini":
        return gemini.generate(model, instructions, messages, max_tokens, tools, preview=preview, timeout=timeout)
    if hosted.provider() != "groq":
        raise ValueError("No compatible chat provider configured")
    body = {
        "model": model,
        "messages": [{"role": "system", "content": instructions}, *messages],
        "max_completion_tokens": max_tokens,
        "stream": True,
    }
    if model in GPT_OSS:
        body.update(reasoning_effort="low", include_reasoning=False)
    if tools:
        body["tools"] = [
            {"type": "function", "function": {key: tool[key] for key in ("name", "description", "parameters")}}
            for tool in tools
        ]
    started = perf_counter()
    with httpx.stream("POST", GROQ_CHAT, headers={"Authorization": f"Bearer {os.environ['GROQ_API_KEY']}"},
                      json=body, timeout=timeout or 8) as response:
        response.raise_for_status()
        return read_groq(response.iter_lines(), started)


def read_groq(lines, started):
    first_ms = finish = None
    text, names, arguments = [], [], []
    for line in lines:
        if not line.startswith("data:"):
            continue
        payload = line.removeprefix("data:").strip()
        if payload == "[DONE]":
            break
        for choice in json.loads(payload).get("choices", []):
            finish = choice.get("finish_reason") or finish
            delta = choice.get("delta") or {}
            if delta.get("content"):
                text.append(delta["content"])
            for call in delta.get("tool_calls") or []:
                if call["index"] != 0:
                    raise ValueError("Multiple model tool calls")
                function = call.get("function") or {}
                names.append(function.get("name") or "")
                arguments.append(function.get("arguments") or "")
            if first_ms is None and (text or names):
                first_ms = (perf_counter() - started) * 1000
    if finish not in {"stop", "tool_calls"} or bool(names) != (finish == "tool_calls"):
        raise ValueError("Groq stream did not complete normally")
    call = ("".join(names), json.loads("".join(arguments))) if names else None
    return gemini.Reply("".join(text), call, first_ms)
