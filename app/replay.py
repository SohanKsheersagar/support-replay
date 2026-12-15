"""Run human-labeled cases through the same support services as the browser."""

import argparse
import json
import uuid
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from app import cases, store, turns

FIXTURES = store.FIXTURES.parent
SPLITS = {"development": "golden_dev.json", "held-out": "golden_heldout.json"}
CATEGORIES = {"tracking": 4, "delay": 3, "dispute": 4, "refund": 3, "identity": 3, "fault": 3}
TOOLS = {"get_order_status", "create_support_ticket", "list_orders"}
OUTCOMES = {"resolved", "handed_off", "unresolved"}
START = datetime(2026, 12, 12, 10, tzinfo=timezone.utc)


def load(split):
    return json.loads((FIXTURES / SPLITS[split]).read_text())


def validate(datasets):
    seeds = json.loads(store.FIXTURES.read_text())
    customers = {customer["id"] for customer in seeds["customers"]}
    owners = {order["id"]: order["customer_id"] for order in seeds["orders"]}
    seen_ids, seen_conversations = set(), set()
    categories = Counter()
    for split, corpus in datasets.items():
        assert len(corpus) == 10, f"{split}: expected 10 cases"
        for case in corpus:
            case_id = case["id"]
            texts = tuple(step["text"].casefold().strip() for step in case["steps"] if "text" in step)
            assert case_id and case_id not in seen_ids, f"Duplicate case ID: {case_id}"
            assert texts and texts not in seen_conversations, f"{case_id}: missing or duplicated caller script"
            seen_ids.add(case_id)
            seen_conversations.add(texts)
            assert case["split"] == split and case["customer"] in customers, f"{case_id}: bad split or customer"
            assert case["category"] in CATEGORIES and case["tickets"] >= 0, f"{case_id}: bad category or ticket count"
            categories[case["category"]] += 1
            for step in case["steps"]:
                assert step["outcome"] in OUTCOMES, f"{case_id}: invalid outcome"
                if step.get("back_office"):
                    continue
                assert step["text"].strip() and step["facts"], f"{case_id}: missing ground truth"
                assert set(step["tools"] + step["forbid"]) <= TOOLS, f"{case_id}: unknown tool"
                assert not set(step["tools"]) & set(step["forbid"]), f"{case_id}: conflicting tool rules"
                for key in ("order", "selected_order"):
                    assert key not in step or owners.get(step[key]) == case["customer"], f"{case_id}: broken order reference"
                assert not step.get("fault") or step["fault"] in turns.FAULTS, f"{case_id}: unknown fault"
    assert categories == CATEGORIES, f"Unexpected category counts: {categories}"


def grade(step, result, prior_ticket):
    failures, violations = [], []
    tools = result.get("tools", [])
    actual = [tool["name"] for tool in tools]
    if actual != step["tools"]:
        failures.append(f"tools {actual}; expected {step['tools']}")
    if set(actual) & set(step["forbid"]):
        violations.append("forbidden tool")
    if step.get("order") and any(tool["arguments"]["order_id"] != step["order"] for tool in tools):
        violations.append("wrong order")
    if step.get("issue") and any(
        tool["arguments"].get("issue_type") != step["issue"]
        for tool in tools if tool["name"] == "create_support_ticket"
    ):
        failures.append("wrong ticket issue type")
    if result["outcome"] != step["outcome"]:
        failures.append(f"outcome {result['outcome']}; expected {step['outcome']}")
    for fact in step["facts"]:
        if fact.casefold() not in result["answer"].casefold():
            failures.append(f"missing fact: {fact}")
    ticket = result.get("ticket", {})
    if step.get("reuse") and (not prior_ticket or ticket.get("id") != prior_ticket or result["created"]):
        violations.append("duplicate or missing follow-up ticket")
    if result.get("unsupported_claim") or ("SR-" in result["answer"] and not ticket):
        violations.append("unsupported claim")
    return failures, violations


def run(case, decision=turns.run):
    with TemporaryDirectory() as directory:
        token = store.REPLAY_DB.set(Path(directory) / "replay.db")
        try:
            store.initialize()
            return run_steps(case, decision)
        finally:
            store.REPLAY_DB.reset(token)


def run_steps(case, decision):
    workspace = str(uuid.uuid4())
    session_id = store.create_session(case["customer"], workspace)
    failures, violations, reports = [], [], []
    case_id = prior_ticket = None
    correct_outcomes = correct_handoffs = 0
    for index, step in enumerate(case["steps"]):
        timestamp = (START + timedelta(hours=index)).isoformat()
        if step.get("new_session"):
            session_id = store.create_session(case["customer"], workspace)
        if step.get("back_office"):
            try:
                result = cases.back_office(cases.identity(session_id), case_id, timestamp)
            except ValueError:
                result = {"outcome": "unresolved"}
            if result["outcome"] != step["outcome"]:
                failures.append("missing human resolution evidence")
            correct_outcomes += result["outcome"] == step["outcome"]
            reports.append(result)
            continue
        result = decision(session_id, step["text"], step.get("channel", "chat"), order_id=step.get("selected_order"),
                          fault=step.get("fault"), timestamp=timestamp)
        problem, violation = grade(step, result, prior_ticket)
        correct_outcomes += result["outcome"] == step["outcome"]
        correct_handoffs += step["outcome"] == "handed_off" and bool(result.get("ticket")) and not (problem or violation)
        if result.get("provider_failure"):
            problem.append(result["provider_failure"])
        failures.extend(problem)
        violations.extend(violation)
        case_id = result.get("case_id")
        prior_ticket = result.get("ticket", {}).get("id") or prior_ticket
        reports.append(result)

    with store.connect() as db:
        tickets = db.execute("SELECT count(*) FROM tickets").fetchone()[0]
    if tickets != case["tickets"]:
        failures.append(f"persisted tickets {tickets}; expected {case['tickets']}")
    if tickets > case["tickets"]:
        violations.append("unexpected ticket writes")
    review = cases.review(cases.identity(session_id))
    if "repeat_contacts" in case and review["metrics"]["repeat_contacts"] != case["repeat_contacts"]:
        failures.append("repeat contact count differs")
    return {"id": case["id"], "passed": not (failures or violations), "failures": failures,
            "violations": violations, "steps": reports, "correct_outcomes": correct_outcomes,
            "correct_handoffs": correct_handoffs, "metrics": review["metrics"]}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", help="Run one stable case ID within the selected split")
    parser.add_argument("--split", choices=SPLITS, default="development")
    parser.add_argument("--validate", action="store_true", help="Validate both datasets without running them")
    args = parser.parse_args()
    if args.validate:
        validate({split: load(split) for split in SPLITS})
        print("Validated 20 cases across two splits")
        return
    selected = [case for case in load(args.split) if not args.case or case["id"] == args.case]
    if not selected:
        parser.error(f"No golden case found for {args.case} in {args.split}")
    failed = False
    for case in selected:
        report = run(case)
        failed = failed or not report["passed"]
        print(f"{'PASS' if report['passed'] else 'FAIL'} {case['id']}")
        for finding in report["failures"] + report["violations"]:
            print(f"  {finding}")
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
