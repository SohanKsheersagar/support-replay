"""Request budgets for the local demo and its shared hosted deployment."""

import os
from collections import OrderedDict, deque
from threading import Lock
from time import monotonic

from fastapi import HTTPException

from app import store

_WINDOWS = OrderedDict()
_LOCK = Lock()
LIMIT_MESSAGE = "Demo request limit reached. Wait a minute and try again."


def budget(name, default):
    try:
        return max(1, int(os.getenv(name) or default))
    except ValueError:
        return default


def live_reasoning():
    require("live_reasoning", "deployment", budget("SUPPORT_REPLAY_REASONING_BUDGET", 240), seconds=3600)


def require(scope, key, budget, seconds=60):
    if key == "deployment" and store.database_url():
        with store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM request_budgets WHERE scope=? AND requested_at <= CURRENT_TIMESTAMP - make_interval(secs => ?)",
                       (scope, seconds))
            used = db.execute("SELECT count(*) AS used FROM request_budgets WHERE scope=?", (scope,)).fetchone()
            if used["used"] >= budget:
                raise HTTPException(429, LIMIT_MESSAGE)
            db.execute("INSERT INTO request_budgets VALUES (?, CURRENT_TIMESTAMP)", (scope,))
        return
    now = monotonic()
    with _LOCK:
        bucket = _WINDOWS.setdefault((scope, key), deque())
        _WINDOWS.move_to_end((scope, key))
        if len(_WINDOWS) > 2048:
            _WINDOWS.popitem(last=False)
        while bucket and now - bucket[0] >= seconds:
            bucket.popleft()
        if len(bucket) >= budget:
            raise HTTPException(429, LIMIT_MESSAGE)
        bucket.append(now)
