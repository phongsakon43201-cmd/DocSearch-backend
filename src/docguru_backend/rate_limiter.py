from __future__ import annotations

import asyncio
import logging
import math
import secrets
import time
from dataclasses import dataclass

from redis.asyncio import Redis
from redis.exceptions import RedisError

logger = logging.getLogger(__name__)

_SLIDING_WINDOW_LUA = """
local key = KEYS[1]
local now = tonumber(ARGV[1])
local window = tonumber(ARGV[2])
local limit = tonumber(ARGV[3])
local member = ARGV[4]
redis.call('ZREMRANGEBYSCORE', key, '-inf', now - window)
local count = redis.call('ZCARD', key)
local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
if count >= limit then
  local retry = math.max(1, math.ceil((tonumber(oldest[2]) + window - now) / 1000))
  return {0, 0, retry}
end
redis.call('ZADD', key, now, member)
redis.call('PEXPIRE', key, window)
count = count + 1
local reset = window / 1000
if count > 0 then
  local first = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
  reset = math.max(1, math.ceil((tonumber(first[2]) + window - now) / 1000))
end
return {1, math.max(0, limit - count), reset}
"""


@dataclass(frozen=True)
class RateLimitDecision:
    allowed: bool
    limit: int
    remaining: int
    reset_after: int
    backend: str


class InMemorySlidingWindow:
    """Thread-safe process-local fallback implementing a per-key sliding window."""

    def __init__(self):
        self._events: dict[str, list[float]] = {}
        self._lock = asyncio.Lock()

    async def decide(self, key: str, limit: int, window_seconds: float) -> RateLimitDecision:
        now = time.monotonic()
        cutoff = now - window_seconds
        async with self._lock:
            for event_key, events in tuple(self._events.items()):
                if not events or events[-1] <= cutoff:
                    self._events.pop(event_key, None)
            active = [timestamp for timestamp in self._events.get(key, ()) if timestamp > cutoff]
            allowed = len(active) < limit
            if allowed:
                active.append(now)
            self._events[key] = active
            reset = max(1, math.ceil(active[0] + window_seconds - now)) if active else 1
            return RateLimitDecision(allowed, limit, max(0, limit - len(active)), reset, "memory-fallback")


class RateLimiter:
    """Apply an atomic Valkey sliding window and fail open to a local equivalent."""

    def __init__(self, valkey: Redis | None, *, limit: int = 60, window_seconds: int = 60,
                 fallback: InMemorySlidingWindow | None = None):
        if limit < 1 or window_seconds < 1:
            raise ValueError("Rate limit and window must be positive")
        self._valkey = valkey
        self._limit = limit
        self._window_seconds = window_seconds
        self._fallback = fallback or InMemorySlidingWindow()

    async def allow(self, key: str) -> RateLimitDecision:
        if self._valkey is not None:
            try:
                now_ms = int(time.time() * 1000)
                allowed, remaining, reset = await self._valkey.eval(
                    _SLIDING_WINDOW_LUA, 1, f"docguru:rate:{key}", now_ms,
                    int(self._window_seconds * 1000), self._limit, secrets.token_hex(12),
                )
                return RateLimitDecision(bool(allowed), self._limit, int(remaining), int(reset), "valkey")
            except (RedisError, OSError, TimeoutError, asyncio.TimeoutError) as error:
                logger.warning("Valkey rate limiter unavailable; using in-memory fallback: %s", error)
        return await self._fallback.decide(key, self._limit, self._window_seconds)
