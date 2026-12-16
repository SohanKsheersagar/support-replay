"""Measure live browser voice latency and reliability across 30+ runs."""

import argparse
import base64
import json
import random
import time
from collections import Counter
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from scripts.voice_latency_report import (backoff_delay, collect_runs, failure_label, is_complete,
                                          reliability_summary, summarize)

CLIPS = [("Priya Shah", "spoken-id.wav"), ("Arjun Rao", "background-noise.wav"), ("Meera Iyer", "interrupt-first.wav")]

INIT_SCRIPT = """(() => {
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


def wait_turn(page, done_turns, turn, timeout_s=90):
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
                return []
            page.wait_for_timeout(2000)


def run_call(browser, base, customer, clip_b64, turns_in_call, pause_s):
    context = browser.new_context()
    context.add_init_script(INIT_SCRIPT)
    page = context.new_page()
    errors, done_turns, sid = [], set(), None
    counts = {"started": False, "commits": 0, "transcripts": 0, "timeouts": 0, "ws_connects": 0}
    page.on("pageerror", lambda err: errors.append(str(err)))

    def on_ws(ws):
        counts["ws_connects"] += 1
        ws.on("framesent", lambda p: isinstance(p, str) and json.loads(p).get("type") == "commit"
              and counts.__setitem__("commits", counts["commits"] + 1))

        def on_recv(p):
            if not isinstance(p, str):
                return
            e = json.loads(p)
            if e.get("type") == "transcript":
                counts["transcripts"] += 1
            elif e.get("type") in {"reply_done", "audio_unavailable"} and e.get("turn") is not None:
                done_turns.add(e["turn"])

        ws.on("framereceived", on_recv)

    page.on("websocket", on_ws)
    try:
        page.goto(base, timeout=60000)
        page.locator("#customer option").first.wait_for(state="attached", timeout=30000)
        page.locator("#customer").select_option(label=customer)
        page.get_by_role("button", name="Start support session").click()
        expect(page.get_by_role("heading", name=f"Viewing as {customer}")).to_be_visible(timeout=20000)
        sid = page.evaluate("localStorage.getItem('supportReplaySession')")
        page.get_by_role("button", name="Talk to support").click()
        expect(page.locator("#voice-state")).to_contain_text("Listening ·", timeout=30000)
        counts["started"] = True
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
        events = fetch_events(page, base, sid)
        counts["ws_reconnects"] = max(0, counts.pop("ws_connects") - 1)
        failures = [failure_label(e["detail"]) for e in events
                    if e["kind"] == "provider_failure" or (e["kind"] == "reply" and (e.get("detail") or {}).get("failure"))]
        return sid, collect_runs(events), counts, failures, None
    except Exception as exc:
        counts["ws_reconnects"] = max(0, counts.pop("ws_connects") - 1)
        if isinstance(exc, TimeoutError) or "Timed out on turn" in str(exc):
            counts["timeouts"] += 1
        events = fetch_events(page, base, sid) if sid else []
        failures = [failure_label(e["detail"]) for e in events
                    if e["kind"] == "provider_failure" or (e["kind"] == "reply" and (e.get("detail") or {}).get("failure"))]
        if not counts["started"] and not failures:
            msg = str(exc).lower()
            failures.append("call_limit" if "limit" in msg else "page_load_timeout" if "timeout" in msg else "voice_setup_failed")
        return sid, collect_runs(events), counts, failures, str(exc)
    finally:
        context.close()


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
    encoded = {name: base64.b64encode((Path(__file__).resolve().parents[1] / "fixtures/audio" / name).read_bytes()).decode()
               for _, name in CLIPS}
    all_runs, sessions, failures_by_status = [], [], Counter()
    started_at, call_index, failures, streak = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), 0, 0, 0
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=args.chromium, headless=not args.headed,
                                     args=["--autoplay-policy=no-user-gesture-required"])
        while sum(1 for r in all_runs if is_complete(r)) < args.runs and failures < 50:
            started = time.monotonic()
            customer, clip = CLIPS[call_index % len(CLIPS)]
            batch = min(args.per_call, max(1, args.runs - sum(1 for r in all_runs if is_complete(r))))
            sid, runs, counts, call_failures, err = run_call(browser, args.base, customer, encoded[clip], batch, args.pause)
            all_runs.extend(runs)
            failures_by_status.update(call_failures)
            complete_runs = [r for r in all_runs if is_complete(r)]
            sessions.append({"session_id": sid, "customer": customer, "clip": clip, **counts, "count": len(runs),
                             "complete": sum(1 for r in runs if is_complete(r)), "error": err,
                             "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
            if err:
                failures, streak = failures + 1, streak + 1
                print(f"[{time.strftime('%H:%M:%S')}] Call {call_index + 1} failed ({failures}): {err}", flush=True)
            else:
                streak = 0
                print(f"[{time.strftime('%H:%M:%S')}] Call {call_index + 1} ({customer}/{clip}): "
                      f"{sessions[-1]['complete']}/{len(runs)} complete (total {len(complete_runs)}/{args.runs})", flush=True)
            if args.out:
                Path(args.out).write_text(json.dumps({
                    "started_at": started_at, "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    "reliability": reliability_summary(sessions, len(complete_runs), failures_by_status),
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

    complete_runs = [r for r in all_runs if is_complete(r)]
    print(json.dumps(reliability_summary(sessions, len(complete_runs), failures_by_status), indent=2))
    for row in summarize(complete_runs):
        print(f"{row['stage']}: n={row['n']} p50={row['p50_ms']} ms p95={row['p95_ms']} ms (min={row['min_ms']}, max={row['max_ms']})")


if __name__ == "__main__":
    main()
