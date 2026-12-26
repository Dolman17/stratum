"""Fixed-window limits in Redis. If Redis is down a per-process window applies, so limits never vanish."""

from __future__ import annotations

import time
from collections import defaultdict
from functools import lru_cache

import redis

from .config import get_settings
from .errors import ApiError

_local: dict[str, list[float]] = defaultdict(list)


@lru_cache
def client() -> redis.Redis:
    return redis.Redis.from_url(get_settings().redis_url, socket_timeout=1, socket_connect_timeout=1)


def limit(key: str, count: int, seconds: int) -> None:
    window = int(time.time()) // seconds
    try:
        name = f"stratum:limit:{key}:{window}"
        used = int(client().incr(name))  # type: ignore[arg-type]
        if used == 1:
            client().expire(name, seconds)
    except redis.RedisError:
        cutoff = time.monotonic() - seconds
        _local[key] = [t for t in _local[key] if t > cutoff] + [time.monotonic()]
        used = len(_local[key])
    if used > count:
        raise ApiError(429, "rate_limited", "Too many requests. Wait a few minutes and try again")
