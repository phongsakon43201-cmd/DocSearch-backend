# 01: Manage scoped tenant API keys

**Type:** task
**What to build:** Tenant operators can create API keys with a one-time plaintext reveal, view masked keys, and revoke or delete credentials.
**Blocked by:** None (can start immediately)
**Status:** ready-for-agent

- [ ] Generated keys use the `dg_live_` prefix and only SHA-256 hashes are persisted.
- [ ] Create/list/revoke/delete endpoints are tenant-scoped; list output never includes plaintext or hashes.
- [ ] Active keys update `last_used_at`; missing, invalid, or revoked keys return 401 and insufficient scopes return 403.
- [ ] A protected example route exercises `verify_api_key` and `require_scope` without changing existing `/v1/query` behavior.
