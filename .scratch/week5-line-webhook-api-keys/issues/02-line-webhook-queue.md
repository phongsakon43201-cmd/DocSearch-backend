# 02: Verify and queue LINE webhook events

**Type:** task
**What to build:** LINE can deliver signed events that DocGuru authenticates, maps to a tenant, persists idempotently, and acknowledges immediately.
**Blocked by:** None (can start immediately)
**Status:** ready-for-agent

- [ ] PostgreSQL stores LINE destination mappings and webhook jobs with event/message deduplication.
- [ ] Missing/invalid signature or unset channel secret returns 401; valid raw-body HMAC returns HTTP 200.
- [ ] Tenant resolution uses destination mapping with only configured local-development fallback.
- [ ] Duplicate event or message deliveries do not create another job or repeat inspection.
- [ ] Tenant-scoped job status endpoint returns persisted job state.
