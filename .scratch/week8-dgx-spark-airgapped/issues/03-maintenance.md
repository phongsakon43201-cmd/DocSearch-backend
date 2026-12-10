# 03: Maintain and audit stored search data

Type: task
Status: resolved
Blocked by: 02

**What to build:** Operators can preview or execute index optimization, expired soft-delete cleanup, and drift audit against production data services.

- [x] Daily orphan cleanup uses a 30-day retention period and dry-run mode.
- [x] Weekly optimization and drift audit report useful outcomes.
- [x] Integration tests exercise PostgreSQL 17 and Qdrant 1.20.3 behavior.

## Answer

Implemented dry-run-by-default cleanup of expired Qdrant points, weekly optimizer requests, and latest-point/collection-contract drift audit. PostgreSQL document versions and storage ledger records remain intact; live PostgreSQL 17 and Qdrant 1.20.3 integration tests pass.
