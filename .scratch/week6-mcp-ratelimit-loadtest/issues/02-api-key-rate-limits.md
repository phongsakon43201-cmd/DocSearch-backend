# 02: Enforce API-key rate limits with Valkey fallback

**Type:** task
**What to build:** API-key clients receive atomic sliding-window rate decisions and useful retry headers, while authenticated requests remain available during Valkey outages.
**Blocked by:** None (can start immediately)
**Status:** resolved

- [x] Local compose runs healthy `valkey/valkey:8-alpine` on port 6379 with a healthcheck.
- [x] Valkey Lua sliding-window limits are atomic and return limit, remaining, and reset metadata.
- [x] Requests with an API key on `/v1/query` are limited; 429 responses include `Retry-After`.
- [x] Valkey timeouts/unavailability use an in-memory sliding-window fallback, warning log, and `X-RateLimit-Backend: memory-fallback`.
- [x] Missing, invalid, revoked, or insufficiently scoped credentials retain correct 401/403 behavior.



## Answer
Valkey 8 uses an atomic Lua sliding window and returns standard limit headers; rejected calls also include Retry-After. Valkey outages log a warning and fall back to an in-memory window. API-key last_used_at writes are throttled to once per minute to reduce a hot-row serialization point while retaining recent-use visibility.
