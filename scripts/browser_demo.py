"""Run the offline acceptance walkthrough in an isolated Chromium profile."""

import argparse
import json
import re
from pathlib import Path
from statistics import median
from time import monotonic

from playwright.sync_api import expect, sync_playwright


def visit_customer(page, base, name, order=None):
    page.goto(base)
    page.locator("#customer option").first.wait_for(state="attached")
    page.locator("#customer").select_option(label=name)
    page.get_by_role("button", name="Start support session").click()
    expect(page.get_by_role("heading", name=f"Viewing as {name}")).to_be_visible()
    if order:
        page.locator("#order").select_option(order)
    return page.evaluate("localStorage.getItem('supportReplaySession')")


def voice_line(page, text):
    page.locator("#chat-text").fill(text)
    page.get_by_role("button", name="Send chat text as fixture speech").click()


def scripted_call(page):
    page.get_by_role("button", name="Start scripted call").click()
    expect(page.get_by_text("Listening · Deterministic voice fixture", exact=True)).to_be_visible(timeout=20000)


def show(page, milliseconds, video):
    if video:
        page.wait_for_timeout(milliseconds)


def card(page, name):
    return page.get_by_text(name, exact=True).locator("..")


def walkthrough(page, base, video):
    initial = visit_customer(page, base, "Meera Iyer", "30641")
    scripted_call(page)
    voice_line(page, "My kitchen appliance never arrived.")
    expect(page.locator("#messages")).to_contain_text("The carrier lists your kitchen appliance as delivered")
    show(page, 8500, video)
    page.get_by_role("button", name="End call").click()
    page.get_by_role("link", name="Reviewer console").click()
    page.get_by_role("button", name="Analyze failed turn").click()
    expect(card(page, "dispute-1 · proposed")).to_contain_text("reported delivery dispute")
    show(page, 9500, video)
    page.get_by_role("button", name="Load overbroad candidate").click()
    card(page, "overbroad-1 · proposed").get_by_role("button", name="Run replay", exact=True).click()
    bad = card(page, "overbroad-1 · rejected")
    expect(bad).to_be_visible()
    bad.locator("summary").click()
    expect(bad).to_contain_text("tracking-delivered")
    show(page, 10500, video)
    card(page, "dispute-1 · proposed").get_by_role("button", name="Run replay", exact=True).click()
    good = card(page, "dispute-1 · passed")
    good.locator("summary").click()
    expect(good).to_contain_text("passed cases: 10")
    show(page, 9000, video)
    good.get_by_role("button", name="Approve for new sessions").click()
    expect(page.get_by_role("status")).to_contain_text("Active for new sessions: dispute-1")
    show(page, 4500, video)

    revised = visit_customer(page, base, "Meera Iyer", "30641")
    expect(page.locator("#session-label")).to_contain_text("dispute-1")
    scripted_call(page)
    voice_line(page, "It says delivered but there’s no package for 30641.")
    expect(page.locator("#messages")).to_contain_text(re.compile(r"SR-[0-9A-F]+"))
    expect(page.locator("#voice-state")).to_have_text("Speaking", timeout=15000)
    ticket = re.search(r"SR-[0-9A-F]+", page.locator("#messages").inner_text()).group(0)
    voice_line(page, "Actually, track my water bottle.")
    expect(page.locator("#messages")).to_contain_text("The carrier lists your water bottle as in transit")
    show(page, 8500, video)
    page.get_by_role("button", name="End call").click()

    followup = visit_customer(page, base, "Meera Iyer", "30641")
    page.locator("#chat-text").fill("My kitchen appliance is still missing. Any update?")
    page.get_by_role("button", name="Send message").click()
    expect(page.locator("#messages")).to_contain_text(ticket)
    show(page, 8000, video)
    page.get_by_role("link", name="Reviewer console").click()
    expect(page.locator("#outcomes")).to_contain_text("handed off")
    expect(page.locator("#timeline")).to_contain_text("repeat contact")
    show(page, 7500, video)
    page.get_by_role("button", name="Confirm replacement dispatch").click()
    expect(page.locator("#outcomes")).to_contain_text("human-assisted")
    expect(page.locator("#timeline")).to_contain_text(f"REPL-{ticket}")
    show(page, 10500, video)
    page.locator("#session-id").select_option(initial)
    expect(page.locator("#timeline")).to_contain_text("baseline-1")
    page.get_by_role("button", name="Roll back playbook").click()
    expect(page.get_by_role("status")).to_contain_text("Active for new sessions: baseline-1")
    show(page, 14500, video)
    verify_measurements(page, base, [initial, revised, followup])


def verify_measurements(page, base, sessions):
    timing = []
    first_tts = []
    for sid in sessions:
        reviewed = page.request.get(f"{base}/api/review", params={"session_id": sid}).json()
        timing.extend(row for row in reviewed["events"] if row["kind"] == "browser_timing")
        first_tts.extend(row for row in reviewed["events"] if row["kind"] == "turn_timing")
    assert any(row["detail"]["name"] == "interruption_stop" and row["detail"]["ms"] <= 200 for row in timing), timing
    assert any(row["detail"]["name"] == "first_audible" and row["detail"]["tool_backed"] for row in timing), timing
    print(json.dumps({"browser_events": [event["detail"] for event in timing],
                      "server_events": [event["detail"] for event in first_tts]}, indent=2))


def measure_extra(page, base):
    sid = visit_customer(page, base, "Priya Shah")
    scripted_call(page)
    for text in ["Hello", "Could you help me?", "Track one zero four two one", "Track my backpack"] * 3:
        voice_line(page, text)
        expect(page.locator("#voice-state")).to_have_text("Speaking", timeout=15000)
        expect(page.locator("#voice-state")).to_have_text("Listening", timeout=20000)
    page.get_by_role("button", name="End call").click()
    rows = page.request.get(f"{base}/api/review", params={"session_id": sid}).json()["events"]
    for tool_backed in (False, True):
        data = sorted(row["detail"]["ms"] for row in rows if row["kind"] == "browser_timing"
                      and row["detail"]["name"] == "first_audible" and row["detail"]["tool_backed"] == tool_backed)
        assert len(data) == 6, data
        print(json.dumps({"mode": "fixture", "tool_backed": tool_backed, "n": len(data),
                          "median_ms": median(data), "p95_ms": data[-1], "samples_ms": data}))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8000")
    parser.add_argument("--chromium", help="Optional path to an existing Chromium binary")
    parser.add_argument("--video", type=Path)
    parser.add_argument("--measure", action="store_true")
    args = parser.parse_args()
    started = monotonic()
    with sync_playwright() as runner:
        browser = runner.chromium.launch(executable_path=args.chromium, args=["--autoplay-policy=no-user-gesture-required"])
        options = {"viewport": {"width": 1280, "height": 800}}
        if args.video:
            args.video.mkdir(parents=True, exist_ok=True)
            options["record_video_dir"] = str(args.video)
            options["record_video_size"] = {"width": 1280, "height": 800}
        context = browser.new_context(**options)
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        walkthrough(page, args.base, args.video)
        assert not errors, errors
        context.close()
        if args.measure:
            measure_extra(browser.new_page(), args.base)
        browser.close()
    print(f"PASS browser walkthrough ({monotonic() - started:.1f}s)")


if __name__ == "__main__":
    main()
