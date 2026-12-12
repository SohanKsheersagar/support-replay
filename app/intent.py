"""Small deterministic interpreter for guided replay and no-key chat."""

import re

DIGITS = dict(zip("zero oh one two three four five six seven eight nine".split(), "00123456789"))
WORDS = "|".join(DIGITS)
SPOKEN_ID = re.compile(rf"\b(?:{WORDS})(?:[\s,-]+(?:{WORDS})){{4}}\b")


def latest_request(text):
    clean = text.casefold().replace("’", "'")
    # The last clause of an explicit correction supersedes earlier requests.
    return re.split(r"\b(?:actually|correction|sorry, i mean|make that)\b", clean)[-1]


def order_numbers(text):
    ids = set(re.findall(r"\b\d{5}\b", text))
    ids.update("".join(DIGITS[word] for word in re.findall(r"[a-z]+", match))
               for match in SPOKEN_ID.findall(text))
    return ids


def route(text, orders, selected_order=None, last_issue=None):
    latest = latest_request(text)
    ids = order_numbers(latest)
    matches = ids or {order["id"] for order in orders if order["item"] in latest}
    if not matches and selected_order:
        matches = {selected_order}
    if not matches and len(orders) == 1:
        matches = {orders[0]["id"]}
    if len(matches) != 1:
        return None, None
    order_id = matches.pop()

    missing_text = re.sub(r"\b(?:not|never|isn't|wasn't|no longer|no)\s+missing\b", "", latest)
    missing = re.search(
        r"never (?:arrived|received|got|showed up)|(?:didn't|did not|haven't|have not) (?:arrive|received?|get|got)"
        r"|(?:not|nothing) (?:received|arrived|showed up)|missing|not here|not at (?:my|the) (?:door|porch)"
        r"|(?:no|there's no) (?:box|parcel|package)|nothing at (?:my|the) door|still waiting for the replacement",
        missing_text,
    )
    if missing or (last_issue == "missing_delivery" and re.search(r"\b(?:ticket|follow.up|any update|same parcel)\b", latest)):
        return "missing_delivery", order_id
    declined = re.search(r"(?:\bno\b|not|don't|do not)(?:\s+\w+){0,4}\s+refund", latest)
    if "refund" in latest and not declined:
        return "refund", order_id
    if declined or re.search(r"status|track|where|deliver|arriv|eta|update|when|order|on the way", latest):
        return "tracking", order_id
    return None, order_id
