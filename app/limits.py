"""Small request budgets for the single-process demo."""

from collections import OrderedDict, deque
from threading import Lock
from time import monotonic

from fastapi import HTTPException

_WINDOWS = OrderedDict()
_LOCK = Lock()


def live_reasoning():
    require("live_reasoning", "deployment", 120, seconds=3600)


def require(scope, key, budget, seconds=60):
    now = monotonic()
    with _LOCK:
        bucket = _WINDOWS.setdefault((scope, key), deque())
        _WINDOWS.move_to_end((scope, key))
        if len(_WINDOWS) > 2048:
            _WINDOWS.popitem(last=False)
        while bucket and now - bucket[0] >= seconds:
            bucket.popleft()
        if len(bucket) >= budget:
            raise HTTPException(429, "Demo request limit reached. Wait a minute and try again.")
        bucket.append(now)
