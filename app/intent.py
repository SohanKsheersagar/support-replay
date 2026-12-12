"""Identify supported order actions before allowing a provider tool call."""

import re

DIGITS = dict(zip("zero oh one two three four five six seven eight nine".split(), "00123456789"))
WORDS = "|".join(DIGITS)
SPOKEN_ID = re.compile(rf"\b(?:{WORDS})(?:[\s,-]+(?:{WORDS})){{4}}\b")
TOOL_ACTIONS = {"tracking", "missing_delivery", "refund"}
ORDER_ACTIONS = TOOL_ACTIONS | {"price", "payment", "order_details", "return"}

REPEAT = re.compile(
    r"\b(?:couldn't hear(?: you| that)?|can't hear(?: you| that)?|didn't hear(?: you| that)?|"
    r"(?:please )?repeat (?:that|it|what you said)|say (?:that|it) again|what did you say)\b"
    r"|\brepeat[.!? ]*$"
)
PRICE = re.compile(r"\b(?:price|cost|charged|total|how much)\b")
PRICE_FOLLOWUP = re.compile(
    r"(?:(?:what is|what's|tell me) (?:the )?)?(?:price|cost|total)|"
    r"how much(?: (?:is it|was it|does it cost))?|\bhow much (?:did i pay|was i charged)\b.*"
)
PAYMENT = re.compile(r"\b(?:payment method|payment type|what did i pay with|paid with|how did i pay)\b")
PAYMENT_FOLLOWUP = re.compile(
    r"(?:(?:what (?:is|was) (?:my|the) |my )?payment (?:method|type)|"
    r"what payment method did i use|what did i pay with|how did i pay)"
)
OTHER_DETAIL = re.compile(
    r"\b(?:tracking (?:number|id|link)|(?:shipping|delivery|billing) address|postal address|wallet balance|"
    r"(?:courier|driver)(?:'s)? (?:name|phone|number)|phone number|card number|"
    r"model number|serial number|warranty|subtotal|tax|discount|invoice|receipt)\b"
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


def refund_destination(text):
    choice = latest_request(text).strip(" .!?,")
    choice = re.sub(r"^(?:(?:please|yes|put it|send it|credit it|refund it|back|to|in|on|"
                    r"i prefer|i'd like|i would like|could you|i want|it|that|the|my)[,\s]+)+", "", choice)
    choice = re.sub(r"\s+please$", "", choice)
    if choice in {"wallet", "store wallet"}:
        return "wallet"
    if re.fullmatch(r"(?:original|same)(?: payment method| paid method| form of payment| payment| card| upi| method)?", choice):
        return "original"
    return None


def route(text, orders, selected_order=None, last_issue=None, pending_action=None):
    latest = latest_request(text)
    if refund_destination(text):
        return "refund_destination", selected_order
    for pattern, action in ((OTHER_DETAIL, "detail_unavailable"), (IDENTITY, "identity"), (REPEAT, "repeat")):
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
    if action not in {"refund", "return", "missing_delivery"}:
        if PAYMENT.search(latest) and (order_topic or PAYMENT_FOLLOWUP.fullmatch(latest.strip(" .!?"))):
            action = "payment"
        elif re.search(r"\b(?:order details|order summary|what did i order|ordered on)\b", latest):
            action = "order_details"
        elif PRICE.search(latest) and (
            order_topic or re.search(r"\b(?:the order|my purchase)\b", latest)
            or PRICE_FOLLOWUP.fullmatch(latest.strip(" .!?"))
        ):
            action = "price"
    if action == "out_of_scope" and pending_action in ORDER_ACTIONS and named:
        reference = re.sub(r"^(?:(?:it's|it is|the|my|order|number|for)\s+)+", "", latest.strip(" .!?,"))
        if reference in numbers or SPOKEN_ID.fullmatch(reference) or any(order["item"] == reference for order in orders):
            action = pending_action
    if action not in ORDER_ACTIONS:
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
    returning = re.search(
        r"\b(?:(?:can i|can you|want to|like to|need to|please) return|return (?:my|this|the|order|it|window|policy)"
        r"|returnable|eligible for (?:a )?return)\b", text,
    )
    if (returning or text.strip(" .!?") == "return") and not re.search(r"\b(?:don't|do not) want to return\b", text):
        return "return"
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
