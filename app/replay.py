import argparse
import json
import uuid
from pathlib import Path
from tempfile import TemporaryDirectory
from app import store, support

CASES = Path(__file__).resolve().parent.parent / "fixtures" / "golden_dev.json"


def run(case):
    action = {"tracking": support.tracking, "missing_delivery": support.missing_delivery}[case["action"]]
    with TemporaryDirectory() as directory:
        original_path = store.DB_PATH
        try:
            store.DB_PATH = Path(directory) / "replay.db"
            store.initialize()
            session = store.create_session(case["customer_id"], str(uuid.uuid4()))
            result = action(session, case["order_id"])
            events = store.history(session)
        finally:
            store.DB_PATH = original_path

    assert result["outcome"] == case["outcome"], f"{case['id']}: unexpected outcome"
    assert case["required"].casefold() in result["answer"].casefold(), f"{case['id']}: missing {case['required']}"
    assert [event["event_type"] for event in events] == [case["event"]], f"{case['id']}: unexpected evidence"
    ticket = result.get("ticket")
    assert (ticket["id"] if ticket else None) == events[0]["ticket_id"], f"{case['id']}: ticket differs from the evidence"
    assert bool(ticket) == case["has_ticket"], f"{case['id']}: unexpected ticket state"
    print(f"PASS {case['id']}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", help="Run one stable case ID")
    args = parser.parse_args()
    cases = json.loads(CASES.read_text())
    selected = [case for case in cases if case["id"] == args.case] if args.case else cases
    if not selected:
        parser.error(f"No golden case found for {args.case}")
    for case in selected:
        run(case)


if __name__ == "__main__":
    main()
