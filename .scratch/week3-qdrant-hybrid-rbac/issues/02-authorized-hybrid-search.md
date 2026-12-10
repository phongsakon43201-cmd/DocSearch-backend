# 02: Search authorized document chunks with hybrid RRF

**What to build:** Users can retrieve relevant current chunks through dense and sparse search while tenant, role, and optional path restrictions apply to every candidate.

**Blocked by:** 01: Create the production Qdrant collection

**Status:** resolved

- [x] Search calls use the supported query-points interface and combine dense and BM25 results with RRF.
- [x] Tenant, latest-version, and effective-role restrictions are mandatory for dense and sparse candidates.
- [x] Optional file path prefix filtering limits results without weakening other restrictions.
- [x] Tests prove tenant isolation, role isolation, and path-prefix behavior.

## Answer

Dense and hybrid retrieval use `QdrantClient.query_points()`; both hybrid prefetches carry the mandatory tenant, latest, and effective-role filter, with optional prefix matching. Live integration tests verified RRF, tenant isolation, restricted-role exclusion, and file path prefix behavior.
