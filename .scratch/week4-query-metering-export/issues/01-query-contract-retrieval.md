# 01: Authorized hybrid query and retrieval contract

Type: task
Status: resolved
Blocked by: None

**What to build:** A tenant user can ask a question and receive sources from authorized latest DocumentChunks, with Qdrant route affinity preserved and tabular questions routed to DuckDB.

- [x] `/v1/query` accepts tenant, question, roles, user/session identity, optional path prefix, and limit.
- [x] Hybrid RRF calls Qdrant `query_points()` with tenant, latest, role, and optional prefix hard filters.
- [x] Qdrant requests carry session ID affinity, falling back to user ID.
- [x] Tabular questions use DuckDB and return the same response contract.
- [x] Live integration coverage proves no cross-tenant, restricted-role, or stale-version leakage.

## Answer

Implemented `/v1/query` with Qdrant hybrid RRF, database-level tenant/latest/role/path filters, session/user affinity propagation, and CSV routing through DuckDB. Live coverage confirms the query contract and zero cross-tenant, role, or stale-version leakage.
