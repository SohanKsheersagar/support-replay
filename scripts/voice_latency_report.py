"""Reporting and backoff helpers for live voice latency benchmarks."""

import math
import random


def percentile(values, p):
    ordered = sorted(values)
    return ordered[max(0, min(len(ordered) - 1, math.ceil((p / 100) * len(ordered)) - 1))]


def collect_runs(events):
    turns = {}
    for event in events:
        detail = event.get("detail") or {}
        if (turn := detail.get("turn")) is None:
            continue
        row = turns.setdefault(turn, {})
        if event["kind"] == "turn_timing":
            row["server"] = detail
        elif event["kind"] == "browser_timing":
            row.setdefault("browser", {})[detail["name"]] = detail["ms"]
    return [turns[t] for t in sorted(turns)]


def is_complete(run):
    s, b = run.get("server") or {}, run.get("browser") or {}
    return (all(s.get(k) is not None for k in ("transcription_ms", "transcription_to_first_token_ms",
                                                "first_token_to_first_phrase_ms", "kokoro_first_chunk_ms"))
            and all(b.get(k) is not None for k in ("speech_to_transcript", "chunk_to_playback", "first_audible")))


def failure_label(detail):
    name = detail.get("failure") or "unknown"
    return f"{name} ({detail['status']})" if detail.get("status") is not None else name


def backoff_delay(err, consecutive_failures):
    msg = err.lower()
    base, cap = ((60.0, 900.0) if "transcription" in msg else (60.0, 600.0) if "limit" in msg else (10.0, 180.0))
    ceiling = min(cap, base * (2 ** max(0, consecutive_failures - 1)))
    return ceiling * 0.5 + random.uniform(0, ceiling * 0.5)


def summarize(all_runs):
    metrics = [
        ("Speech-end -> transcription complete (browser)", lambda r: r.get("browser", {}).get("speech_to_transcript")),
        ("Commit -> transcription complete (server)", lambda r: r.get("server", {}).get("transcription_ms")),
        ("First Gemini request -> first token", lambda r: r.get("server", {}).get("gemini_1_first_token_ms")),
        ("First Gemini token -> tool call", lambda r: r.get("server", {}).get("gemini_1_token_to_tool_ms")),
        ("Tool execution (DB/API only)", lambda r: r.get("server", {}).get("tool_execution_ms")),
        ("Second Gemini request -> first token", lambda r: r.get("server", {}).get("gemini_2_first_token_ms")),
        ("Second token -> complete phrase", lambda r: r.get("server", {}).get("gemini_2_token_to_phrase_ms")),
        ("Kokoro request -> first audio chunk", lambda r: r.get("server", {}).get("kokoro_first_chunk_ms")),
        ("First audio chunk -> browser playback", lambda r: r.get("browser", {}).get("chunk_to_playback")),
        ("Overall speech-end -> first audible response", lambda r: r.get("browser", {}).get("first_audible")),
    ]
    return [{"stage": label, "n": len(vals), "min_ms": round(min(vals), 1), "p50_ms": round(percentile(vals, 50), 1),
             "p95_ms": round(percentile(vals, 95), 1), "max_ms": round(max(vals), 1)}
            for label, getter in metrics if (vals := [v for r in all_runs if (v := getter(r)) is not None])]


def reliability_summary(sessions, complete_count, failure_counts):
    attempted_starts = len(sessions)
    ok_starts = sum(1 for s in sessions if s["started"])
    commits = sum(s["commits"] for s in sessions)
    transcripts = sum(s["transcripts"] for s in sessions)
    turns_ok = sum(s["count"] for s in sessions)
    timeouts = sum(s["timeouts"] for s in sessions)
    reconnects = sum(s.get("ws_reconnects", 0) for s in sessions)
    reconnect_ok = sum(s.get("ws_reconnects", 0) for s in sessions if s.get("ws_reconnects", 0) and s.get("error") is None)
    rate = lambda ok, total: round(ok / total, 3) if total else None
    return {
        "session_starts": {"successful": ok_starts, "attempted": attempted_starts, "rate": rate(ok_starts, attempted_starts)},
        "transcriptions": {"successful": transcripts, "attempted": commits, "rate": rate(transcripts, commits)},
        "turns": {"successful": turns_ok, "attempted": commits, "rate": rate(turns_ok, commits)},
        "first_audio": {"successful": complete_count, "attempted": commits, "rate": rate(complete_count, commits)},
        "ws_reconnects": {"count": reconnects, "successful": reconnect_ok, "rate": rate(reconnect_ok, reconnects)},
        "mid_call_timeouts": timeouts,
        "provider_failures_by_status": dict(sorted(failure_counts.items())),
    }
