"""Measure live browser-to-playback voice stage latencies across 30+ runs."""

import argparse
import base64
import json
import math
import random
import time
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

CLIPS = [("Priya Shah", "spoken-id.wav"), ("Arjun Rao", "background-noise.wav"), ("Meera Iyer", "interrupt-first.wav")]

INIT_SCRIPT = """(() => {
  window.__voiceStates = [];
  document.addEventListener("DOMContentLoaded", () => {
    const el = document.querySelector("#voice-state");
    if (el) new MutationObserver(() => window.__voiceStates.push(el.textContent))
      .observe(el, {childList: true, subtree: true, characterData: true});
  });
  let audioCtx, dest;
  navigator.mediaDevices.getUserMedia = async () => {
    if (!audioCtx) { audioCtx = new AudioContext(); dest = audioCtx.createMediaStreamDestination(); }
    if (audioCtx.state === "suspended") await audioCtx.resume();
    return dest.stream;
  };
  window.__playClip = async (b64) => {
    if (!audioCtx) throw new Error("Microphone stream not opened");
    if (audioCtx.state === "suspended") await audioCtx.resume();
    const raw = Uint8Array.from(atob(b64), (c) => c.charCodeAt(0)).buffer;
    const decoded = await audioCtx.decodeAudioData(raw);
    await new Promise((resolve) => {
      const src = audioCtx.createBufferSource();
      src.buffer = decoded;
      src.connect(dest);
      src.onended = () => { src.disconnect(); resolve(); };
      src.start();
    });
  };
})();"""


def percentile(values, p):
    ordered = sorted(values)
    return ordered[max(0, min(len(ordered) - 1, math.ceil((p / 100) * len(ordered)) - 1))]


def collect_runs(events):
    turns = {}
    for event in events:
        detail = event.get("detail") or {}
        turn = detail.get("turn")
        if turn is None:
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


def wait_turn(page, done_turns, turn, timeout_s=50):
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        state = page.locator("#voice-state").text_content() or ""
        if any(w in state.lower() for w in ("unavailable", "ended", "lost", "no speech")):
            raise RuntimeError(f"Call stopped during turn {turn}: {state}")
        if turn in done_turns and state.startswith("Listening"):
            return
        page.wait_for_timeout(200)
    raise TimeoutError(f"Timed out on turn {turn}; state={page.locator('#voice-state').text_content()!r}")


def fetch_events(page, base, sid):
    for attempt in range(3):
        try:
            return page.request.get(f"{base}/api/review", params={"session_id": sid}, timeout=30000).json()["events"]
        except Exception:
            if attempt == 2:
                raise
            page.wait_for_timeout(2000)


def run_call(browser, base, customer, clip_b64, turns_in_call, pause_s):
    context = browser.new_context()
    context.add_init_script(INIT_SCRIPT)
    page = context.new_page()
    errors, done_turns, sid = [], set(), None
    page.on("pageerror", lambda err: errors.append(str(err)))
    page.on("websocket", lambda ws: ws.on("framereceived", lambda p: (
        (e := json.loads(p)) and e.get("type") in {"reply_done", "audio_unavailable"}
        and e.get("turn") is not None and done_turns.add(e["turn"])
    ) if isinstance(p, str) else None))
    try:
        page.goto(base, timeout=60000)
        page.locator("#customer option").first.wait_for(state="attached", timeout=30000)
        page.locator("#customer").select_option(label=customer)
        page.get_by_role("button", name="Start support session").click()
        expect(page.get_by_role("heading", name=f"Viewing as {customer}")).to_be_visible(timeout=20000)
        sid = page.evaluate("localStorage.getItem('supportReplaySession')")
        page.get_by_role("button", name="Talk to support").click()
        expect(page.locator("#voice-state")).to_contain_text("Listening ·", timeout=30000)
        for turn in range(1, turns_in_call + 1):
            expect(page.locator("#voice-state")).to_contain_text("Listening", timeout=20000)
            page.evaluate("b64 => window.__playClip(b64)", clip_b64)
            wait_turn(page, done_turns, turn)
            if turn < turns_in_call:
                page.wait_for_timeout(int(pause_s * 1000))
        page.wait_for_timeout(800)
        page.get_by_role("button", name="End call").click()
        page.wait_for_timeout(400)
        assert not errors, errors
        return sid, collect_runs(fetch_events(page, base, sid)), None
    except Exception as exc:
        return sid, (collect_runs(fetch_events(page, base, sid)) if sid and done_turns else []), str(exc)
    finally:
        context.close()


def backoff_delay(err, consecutive_failures):
    msg = err.lower()
    base, cap = ((60.0, 900.0) if "transcription" in msg else
                 (60.0, 600.0) if "limit" in msg else (10.0, 180.0))
    ceiling = min(cap, base * (2 ** max(0, consecutive_failures - 1)))
    return ceiling * 0.5 + random.uniform(0, ceiling * 0.5)


def summarize(all_runs):
    metrics = [
        ("Speech-end -> transcription complete (browser)", lambda r: r.get("browser", {}).get("speech_to_transcript")),
        ("Commit -> transcription complete (server)", lambda r: r.get("server", {}).get("transcription_ms")),
        ("Transcription complete -> first Gemini token", lambda r: r.get("server", {}).get("transcription_to_first_token_ms")),
        ("First Gemini token -> first complete phrase", lambda r: r.get("server", {}).get("first_token_to_first_phrase_ms")),
        ("Reply Gemini token -> first complete phrase", lambda r: r.get("server", {}).get("reply_token_to_first_phrase_ms")),
        ("Kokoro request -> first audio chunk", lambda r: r.get("server", {}).get("kokoro_first_chunk_ms")),
        ("First audio chunk -> browser playback", lambda r: r.get("browser", {}).get("chunk_to_playback")),
        ("Overall speech-end -> first audible response", lambda r: r.get("browser", {}).get("first_audible")),
    ]
    return [{"stage": label, "n": len(vals), "min_ms": round(min(vals), 1), "p50_ms": round(percentile(vals, 50), 1),
             "p95_ms": round(percentile(vals, 95), 1), "max_ms": round(max(vals), 1)}
            for label, getter in metrics if (vals := [v for r in all_runs if (v := getter(r)) is not None])]


def parse_args():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="https://support-replay.vercel.app")
    parser.add_argument("--runs", type=int, default=36)
    parser.add_argument("--per-call", type=int, default=3)
    parser.add_argument("--pause", type=float, default=8.0)
    parser.add_argument("--interval", type=float, default=0.0, help="Target seconds between call starts")
    parser.add_argument("--chromium", default="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
    parser.add_argument("--headed", action="store_true")
    parser.add_argument("--out", default="")
    return parser.parse_args()


def main():
    args = parse_args()

    audio_dir = Path(__file__).resolve().parents[1] / "fixtures" / "audio"
    encoded = {name: base64.b64encode((audio_dir / name).read_bytes()).decode() for _, name in CLIPS}
    all_runs, sessions, started_at = [], [], time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    call_index = failures = streak = 0
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=args.chromium, headless=not args.headed,
                                     args=["--autoplay-policy=no-user-gesture-required"])
        while sum(1 for r in all_runs if is_complete(r)) < args.runs and failures < 20:
            started = time.monotonic()
            customer, clip = CLIPS[call_index % len(CLIPS)]
            batch = min(args.per_call, max(1, args.runs - sum(1 for r in all_runs if is_complete(r))))
            sid, runs, err = run_call(browser, args.base, customer, encoded[clip], batch, args.pause)
            all_runs.extend(runs)
            complete_runs = [r for r in all_runs if is_complete(r)]
            if sid:
                sessions.append({"session_id": sid, "customer": customer, "clip": clip, "count": len(runs),
                                 "complete": sum(1 for r in runs if is_complete(r)), "error": err,
                                 "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
            if err:
                failures += 1
                streak += 1
                print(f"[{time.strftime('%H:%M:%S')}] Call {call_index + 1} failed ({failures}): {err}", flush=True)
            else:
                streak = 0
                print(f"[{time.strftime('%H:%M:%S')}] Call {call_index + 1} ({customer}/{clip}): "
                      f"{sum(1 for r in runs if is_complete(r))}/{len(runs)} complete (total {len(complete_runs)}/{args.runs})", flush=True)
            if args.out:
                Path(args.out).write_text(json.dumps({
                    "started_at": started_at, "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    "sessions": sessions, "runs": all_runs, "complete_count": len(complete_runs),
                    "summary": summarize(complete_runs),
                }, indent=2))
            call_index += 1
            if len(complete_runs) < args.runs:
                if err:
                    time.sleep(backoff_delay(err, streak))
                elif args.interval > 0 and (remaining := args.interval - (time.monotonic() - started)) > 0:
                    time.sleep(remaining)
        browser.close()

    for row in summarize([r for r in all_runs if is_complete(r)]):
        print(f"{row['stage']}: n={row['n']} p50={row['p50_ms']} ms p95={row['p95_ms']} ms (min={row['min_ms']}, max={row['max_ms']})")


if __name__ == "__main__":
    main()
