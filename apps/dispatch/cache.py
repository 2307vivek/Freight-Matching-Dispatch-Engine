"""Redis-backed caching helpers for recommendation results.

Invalidation uses a global epoch counter: changing a load or assignment bumps
the epoch, which makes every recommendation key stale at once. Per-driver
epochs would be cheaper at scale and are an easy extension.
"""

from __future__ import annotations

import json
from typing import Any

from django.core.cache import cache

EPOCH_KEY = "dispatch:recommendations:epoch"
RECOMMENDATION_TIMEOUT = 300


def current_epoch() -> int:
    epoch = cache.get(EPOCH_KEY)
    if epoch is None:
        cache.add(EPOCH_KEY, 1, timeout=None)
        epoch = cache.get(EPOCH_KEY) or 1
    return int(epoch)


def bump_epoch() -> int:
    try:
        return cache.incr(EPOCH_KEY)
    except ValueError:
        cache.set(EPOCH_KEY, 2, timeout=None)
        return 2


def recommendation_key(driver_id: int, k: int, profile_key: str) -> str:
    return f"dispatch:recs:{current_epoch()}:{profile_key}:{driver_id}:{k}"


def get_json(key: str) -> Any | None:
    raw = cache.get(key)
    if raw is None:
        return None
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return None


def set_json(key: str, payload: Any, *, timeout: int = RECOMMENDATION_TIMEOUT) -> None:
    cache.set(key, json.dumps(payload), timeout=timeout)
