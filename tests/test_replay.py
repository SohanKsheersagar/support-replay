import pytest

from app import replay


def test_split_balance_and_ground_truth():
    corpus = {split: replay.load(split) for split in replay.SPLITS}
    replay.validate(corpus)
    corpus["held-out"][0]["id"] = corpus["development"][0]["id"]
    with pytest.raises(AssertionError, match="Duplicate case ID"):
        replay.validate(corpus)


@pytest.mark.parametrize("split", replay.SPLITS)
def test_golden_cases(split):
    reports = [replay.run(case) for case in replay.load(split)]
    assert all(row["passed"] for row in reports), [
        (row["id"], row["failures"], row["violations"]) for row in reports if not row["passed"]
    ]
