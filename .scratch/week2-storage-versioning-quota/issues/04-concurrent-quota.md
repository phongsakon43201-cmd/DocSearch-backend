# 04: Enforce quota under concurrent writes and restore deleted documents

Type: task
Status: resolved
Blocked by: 02, 03

**What to build:** Concurrent uploads cannot exceed a tenant's storage limit, and content uploaded again after soft deletion becomes a new active version that requires embedding.

- [x] Re-upload after soft-delete increments version and charges its active size.
- [x] Concurrent uploads near the limit never overshoot the configured quota.
- [x] Concurrent double-delete completes without deadlock and refunds once.
- [x] Quota endpoint reports current limit and active usage.

## Answer

Implemented quota-first row locking for uploads and deletes; concurrent uploads near the tenant limit left usage at 6/10 bytes with one request rejected as 413. Soft-delete followed by re-upload created version 3 and required embedding; all 12 PostgreSQL integration tests passed.
