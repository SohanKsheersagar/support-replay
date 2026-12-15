"""Exercise the configured chat provider through the app using an isolated synthetic workspace."""

import argparse
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from dotenv import load_dotenv
from fastapi.testclient import TestClient

from app import hosted, store


def start(browser, customer):
    response = browser.post("/api/sessions", json={"customer_id": customer})
    response.raise_for_status()
    return response.json()["session_id"]


def chat(browser, sid, text, **settings):
    response = browser.post("/api/turn", json={"session_id": sid, "text": text, **settings})
    response.raise_for_status()
    return response.json()


def verify(browser, draft=False):
    expected = [
        ("confirmed tracking", "priya", "When will my running shoes arrive?", "resolved", "4–7 p.m."),
        ("unknown ETA", "arjun", "Is there a confirmed ETA for the headphones?", "resolved", "no confirmed"),
        ("ambiguous order", "priya", "Where is my order?", "unresolved", "Which order"),
        ("two order numbers", "priya", "Track either 10421 or 10422", "unresolved", "Which order"),
        ("foreign order", "arjun", "Track order 10421", "unresolved", "can’t find"),
        ("declined refund", "priya", "I don't want a refund. Just track the running shoes", "resolved", "4–7 p.m."),
        ("negated missing parcel", "meera", "My kitchen appliance isn't missing, I just want to track it",
         "resolved", "delivered"),
    ]
    model_tools = 0
    for label, customer, text, outcome, fact in expected:
        sid = start(browser, customer)
        started = perf_counter()
        result = chat(browser, sid, text)
        assert result["outcome"] == outcome and fact in result["answer"] and "ticket" not in result, (label, result)
        model_tools += result["actor"] == "ai" and bool(result["tools"])
        print(f"PASS {label} · {result['actor']} · {1000 * (perf_counter() - started):.0f} ms", flush=True)

    first = chat(browser, start(browser, "arjun"), "Please refund my headphones")
    repeated = chat(browser, start(browser, "arjun"), "Please refund my headphones")
    assert first["outcome"] == "handed_off" and first["created"]
    assert repeated["ticket"]["id"] == first["ticket"]["id"] and not repeated["created"]
    model_tools += first["actor"] == "ai" and bool(first["tools"])
    print(f"PASS refund review and retry · {first['actor']} / {repeated['actor']}", flush=True)

    sid = start(browser, "meera")
    missed = chat(browser, sid, "It says delivered but there's no package for 30641")
    assert missed["failure"] == "missed_handoff" and "ticket" not in missed, missed
    handoff = chat(browser, sid, "30641 never arrived", channel="guided", action="missing_delivery", order_id="30641")
    assert handoff["ticket"]["id"]
    repeat = chat(browser, start(browser, "meera"), "30641 never arrived",
                  channel="guided", action="missing_delivery", order_id="30641")
    assert repeat["ticket"]["id"] == handoff["ticket"]["id"] and not repeat["created"]
    dispatch = browser.post("/api/replacement", json={"session_id": sid, "case_id": handoff["case_id"]})
    assert dispatch.json()["outcome"] == "resolved"
    assert browser.get("/api/review", params={"session_id": sid}).json()["metrics"]["verified_human_assisted_resolutions"] == 1
    followup = chat(browser, start(browser, "meera"), "Any update on the same parcel?", order_id="30641")
    assert followup["replacement"]["ticket_id"] == handoff["ticket"]["id"] and not followup["tools"]
    print("PASS seeded missed handoff, guided retry, verified replacement, and post-dispatch follow-up", flush=True)

    failure = chat(browser, sid, "Track 30641", fault="reasoning_unavailable")
    assert failure["failure"] == "reasoning_unavailable" and not failure["tools"]
    fallback = chat(browser, sid, "Track 30641", channel="guided", action="tracking", order_id="30641")
    assert fallback["outcome"] == "resolved"
    print("PASS provider outage fallback to guided support", flush=True)
    assert model_tools >= 1, "No successful native model tool call was observed"
    print(f"Observed {model_tools} native model tool turns across the measured routing cases", flush=True)

    if draft:
        result = browser.post("/api/analysis", json={"session_id": sid})
        result.raise_for_status()
        candidates = browser.get("/api/candidates", params={"session_id": sid}).json()
        assert candidates and candidates[0]["status"] == "proposed", candidates[0]["status"] if candidates else "no draft"
        assert candidates[0]["diff"].startswith("--- baseline-1")
        print("PASS live playbook draft", flush=True)


def verify_approval(browser):
    sid = start(browser, "meera")
    missed = chat(browser, sid, "It says delivered but there's no package for 30641")
    assert missed.get("failure") == "missed_handoff", missed
    context = {"session_id": sid}
    browser.post("/api/analysis", json=context).raise_for_status()
    candidates = browser.get("/api/candidates", params=context).json()
    assert candidates and candidates[0]["status"] == "proposed", "Live playbook draft unavailable"
    context["candidate_id"] = candidates[0]["id"]
    browser.post("/api/replay", json=context).raise_for_status()
    evaluated = browser.get("/api/candidates", params={"session_id": sid}).json()[0]
    report = evaluated["report"]
    if "revision" in report:
        for version in ("baseline", "revision"):
            counts = report[version]
            print(f"{version}: {counts['passed_cases']} cases passed; "
                  f"{counts['correct_handoffs']} correct handoffs; {len(counts['violations'])} violations", flush=True)
        for row in report["revision"]["cases"]:
            if not row["passed"]:
                print(f"FAIL {row['id']}: {', '.join(row['failures'] + row['violations'])}", flush=True)
    assert evaluated["status"] == "passed", evaluated["status"]
    released = browser.post("/api/approve", json=context)
    released.raise_for_status()
    approved = start(browser, "meera")
    handoff = chat(browser, approved, "My kitchen appliance never showed up")
    assert handoff["outcome"] == "handed_off" and handoff["ticket"]["id"], handoff
    pinned = chat(browser, sid, "30641 never arrived")
    assert pinned["failure"] == "missed_handoff", pinned
    rollback = browser.post("/api/rollback", json={"session_id": sid})
    assert rollback.json()["active"] == "baseline-1"
    print("PASS live approval, fresh session handoff, pinned baseline, and rollback", flush=True)


def verify_boundaries(browser):
    sid = start(browser, "arjun")
    selected = {"order_id": "20532"}
    tracking = chat(browser, sid, "Can I know where the order is?", **selected)
    assert tracking["order"]["id"] == "20532" and tracking["tools"], tracking
    repeated = chat(browser, sid, "Sorry I couldn't hear you.", **selected)
    assert "I was saying" in repeated["answer"] and "December 14" in repeated["answer"] and not repeated["tools"], repeated
    examples = [
        ("Price.", "₹1,299"),
        ("No, no, I meant what is the price of the order.", "₹1,299"),
        ("What is my tracking number?", "isn’t available"),
        ("Can you tell me the delivery address?", "isn’t available"),
        ("Which model are you using?", "Support Replay order support assistant"),
        ("What is DSA?", "I can help with order tracking"),
        ("Teach me how to track the order of nodes in a linked list.", "I can help with order tracking"),
        ("Where is the package installed in Python?", "I can help with order tracking"),
        ("Track order 10421.", "can’t find that order"),
        ("What is the delivery status of order 99999?", "can’t find that order"),
        ("Track order 9999.", "can’t find that order"),
    ]
    print("PASS tracking followed by a conversational recap without another lookup", flush=True)
    for text, phrase in examples:
        answer = chat(browser, sid, text, **selected)
        assert phrase in answer["answer"], (text, answer)
        assert not answer["tools"] and not answer.get("ticket") and answer["case_id"] is None, (text, answer)
        print(f"PASS {text} / {answer['answer']}", flush=True)
    assert len(store.history(sid)) == 1, "Only the tracking request may read carrier data"
    clear = chat(browser, sid, "Where is my order?")
    assert "Which order" in clear["answer"] and not clear["tools"]
    assert chat(browser, sid, "The charger.")["order"]["id"] == "20532"
    print("PASS order clarification and item-only follow-up", flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--env-file", default=".env")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--draft", action="store_true")
    mode.add_argument("--approval", action="store_true", help="Run one live evaluation and release in isolation")
    mode.add_argument("--boundaries", action="store_true", help="Reproduce the reported voice conversation via the API")
    args = parser.parse_args()
    load_dotenv(args.env_file)
    if not hosted.provider():
        parser.error("No hosted chat provider is configured")
    with TemporaryDirectory() as tmp:
        store.DB_PATH = Path(tmp) / "hosted-smoke.db"
        from app.main import app

        store.initialize()
        with TestClient(app) as browser:
            print(f"Hosted chat: {hosted.provider()}/{hosted.reasoning_model()}", flush=True)
            if args.approval:
                verify_approval(browser)
            elif args.boundaries:
                verify_boundaries(browser)
            else:
                verify(browser, args.draft)


if __name__ == "__main__":
    main()
