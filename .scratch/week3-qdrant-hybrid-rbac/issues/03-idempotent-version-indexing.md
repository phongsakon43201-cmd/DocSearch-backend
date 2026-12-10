# 03: Index document versions idempotently

**What to build:** Upload retries preserve the existing search index, while changed content becomes searchable before prior versions are hidden.

**Blocked by:** 01: Create the production Qdrant collection

**Status:** resolved

- [x] Stable chunk identifiers derive from tenant, document, version, and chunk position.
- [x] An unchanged content hash skips the Qdrant upsert.
- [x] A new version is upserted as latest before all lower versions are marked non-latest.
- [x] Tests prove retries do not change point count and searches expose only the new version.

## Answer

UUIDv5 point IDs use tenant/document/version/chunk index. Live PostgreSQL-to-Qdrant API tests confirmed the second identical upload reports unchanged and preserves the same point ID/count; a v2 upload leaves v1 non-latest and `query_points()` returns v2 only.
