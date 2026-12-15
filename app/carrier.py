"""Interpret the carrier's stored estimates against the request clock."""

import re
from datetime import datetime, timedelta, timezone

INDIA_TIME = timezone(timedelta(hours=5, minutes=30))
MONTHS = {datetime(2000, month, 1).strftime("%b").casefold(): month for month in range(1, 13)}


def local_time(value):
    try:
        stamp = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return stamp.astimezone(INDIA_TIME) if stamp.tzinfo is not None else None


def deadline(estimate, updated):
    if not estimate or updated is None:
        return None
    if date := re.fullmatch(r"([A-Za-z]{3}) (\d{1,2})", estimate):
        month = MONTHS.get(date[1].casefold())
        if month:
            year = updated.year + (updated.month - month > 6)
            try:
                return datetime(year, month, int(date[2]), tzinfo=INDIA_TIME) + timedelta(days=1)
            except ValueError:
                return None
    if end := re.search(r"\b(1[0-2]|[1-9])(?::([0-5]\d))?\s*([ap])\.?m\.?$", estimate, re.I):
        hour = int(end[1]) % 12 + (12 if end[3].lower() == "p" else 0)
        return updated.replace(hour=hour, minute=int(end[2] or 0), second=0, microsecond=0)
    return None


def facts(order, as_of=None):
    now = local_time(as_of) if as_of is not None else datetime.now(INDIA_TIME)
    eta = order["eta"]
    end = deadline(eta, local_time(order["updated_at"]))
    overdue = bool(now and end and now >= end and order["status"] != "delivered")
    current_estimate = bool(end and now and now < end and order["status"] != "delivered")
    if overdue:
        estimate = f"The {eta} delivery estimate has passed, and the carrier hasn’t provided a new delivery estimate."
    elif current_estimate:
        estimate = f"The confirmed delivery window is {eta}."
    elif eta:
        estimate = f"The last estimate on record was {eta}. I can’t confirm whether it’s still current."
    else:
        estimate = "There is no confirmed delivery estimate yet."
    scan = order["last_event"].rstrip(".")
    if order["status"] == "delayed":
        cause = f"The latest carrier note says {scan}."
    elif overdue:
        cause = "The carrier hasn’t shared a reason for the delay."
    else:
        cause = "The carrier hasn’t reported a delay."
    return {"overdue": overdue, "current_estimate": current_estimate, "facts": {
        "status": f"The carrier lists your {order['item']} as {order['status']}.",
        "estimate": estimate,
        "scan": f"The latest carrier update was {scan}.",
        "cause": cause,
    }}
