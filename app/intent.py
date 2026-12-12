"""Identify supported order actions before allowing a provider tool call."""

import re

DIGITS = dict(zip("zero oh one two three four five six seven eight nine".split(), "00123456789"))
WORDS = "|".join(DIGITS)
SPOKEN_ID = re.compile(rf"\b(?:{WORDS})(?:[\s,-]+(?:{WORDS})){{4}}\b")
TOOL_ACTIONS = {"tracking", "missing_delivery", "refund"}

REPEAT = re.compile(
    r"\b(?:couldn't hear(?: you| that)?|can't hear(?: you| that)?|didn't hear(?: you| that)?|"
    r"(?:please )?repeat (?:that|it|what you said)|say (?:that|it) again|what did you say)\b"
    r"|\brepeat[.!? ]*$"
)
PRICE = re.compile(r"\b(?:prices?|priced|pricing|cost|charged|order total|subtotal|tax|discount|invoice|receipt)\b"
                   r"|\bhow much (?:did i pay|was (?:it|the order)|is (?:it|the order))\b")
OTHER_DETAIL = re.compile(
    r"\b(?:tracking (?:number|id|link)|(?:shipping|delivery|billing) address|postal address|"
    r"(?:courier|driver)(?:'s)? (?:name|phone|number)|phone number|payment method|card number|"
    r"model number|serial number|warranty)\b"
)
IDENTITY = re.compile(r"\b(?:who are you|what are you|which (?:ai )?model|what (?:ai )?model (?:are|do) you|"
                      r"are you (?:a bot|an ai|chatgpt)|what powers you|your system prompt)\b")


def latest_request(text):
    clean = text.casefold().replace("’", "'")
    # The last explicit correction takes precedence.
    parts = re.split(r"\b(?:actually|correction|i meant|i mean|make that)\b", clean)
    return next((part for part in reversed(parts) if part.strip(" .,!?:")), clean)


def order_numbers(text):
    ids = set(re.findall(r"\b\d{5}\b", text))
    ids.update(re.findall(r"\b(?:order|track)(?: number| no\.?)?\s*#?\s*(\d+)\b", text))
    ids.update("".join(DIGITS[word] for word in re.findall(r"[a-z]+", match))
               for match in SPOKEN_ID.findall(text))
    return ids


def route(text, orders, selected_order=None, last_issue=None, pending_action=None):
    latest = latest_request(text)
    for pattern, action in ((PRICE, "price_unavailable"), (OTHER_DETAIL, "detail_unavailable"),
                            (IDENTITY, "identity"), (REPEAT, "repeat")):
        if pattern.search(latest):
            return action, None

    numbers = order_numbers(latest)
    items = {order["id"] for order in orders if order["item"] in latest}
    named = numbers or items
    order_topic = bool(named) or bool(re.search(
        r"\b(?:(?:my|this|that|our|your) (?:orders?|parcel|package|shipment|delivery)"
        r"(?!\s+(?:of|by)\b)|(?:order|parcel|shipment|delivery) status)\b"
        r"|\b(?:where (?:is the order|the order is)|when will the order arrive|track (?:the |an )?order)"
        r"(?=[.!?,]|\s+(?:now|please)\b|$)", latest,
    ))
    action = support_action(latest, order_topic, last_issue)
    if action == "out_of_scope" and pending_action in TOOL_ACTIONS and named:
        reference = re.sub(r"^(?:(?:it's|it is|the|my|order|number|for)\s+)+", "", latest.strip(" .!?,"))
        if reference in numbers or SPOKEN_ID.fullmatch(reference) or any(order["item"] == reference for order in orders):
            action = pending_action
    if action not in TOOL_ACTIONS:
        return action, None
    if not named and selected_order:
        named = {selected_order}
    if not named and len(orders) == 1:
        named = {orders[0]["id"]}
    return action, next(iter(named)) if len(named) == 1 else None


def support_action(text, order_topic, last_issue):
    missing_text = re.sub(r"\b(?:not|never|isn't|wasn't|no longer|no)\s+missing\b", "", text)
    nonreceipt = re.search(
        r"\b(?:never (?:arrived|received|got|showed up)|(?:didn't|did not|haven't|have not) (?:arrive|receive|"
        r"received|get|got)|(?:not|nothing) (?:received|arrived|showed up)|not here|"
        r"not at (?:my|the) (?:door|porch)|no (?:box|parcel|package)|nothing at (?:my|the) door|"
        r"still waiting for the replacement)\b", missing_text,
    )
    repeat_case = last_issue == "missing_delivery" and re.search(r"\b(?:ticket|follow.up|any update|same parcel)\b", text)
    if nonreceipt or repeat_case or (order_topic and re.search(r"\bmissing\b", missing_text)):
        return "missing_delivery"

    declined = re.search(r"\b(?:no|not|don't|do not)(?:\s+\w+){0,4}\s+refund\b", text)
    refund = re.search(r"\b(?:refund (?:my|the|order|this)|(?:want|need|like|request|please|get)\b.{0,30}\brefund)\b", text)
    if not declined and (refund or text.strip(" .!?") == "refund"):
        return "refund"

    track_words = re.search(r"\b(?:track|tracking|status|eta|where|when|shipped|arrive|arriving|on the way|update)\b", text)
    short_followup = re.fullmatch(
        r"(?:(?:can|could|would) you (?:please )?)?(?:check (?:the )?)?"
        r"(?:track it|tracking|(?:order |delivery |shipping )?status|eta|where is it|when will it arrive|any update)"
        r"(?: please)?", text.strip(" .!?"),
    )
    if (order_topic and track_words) or short_followup:
        return "tracking"
    return "out_of_scope"
