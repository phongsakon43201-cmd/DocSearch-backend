# Week 3: Qdrant docsearch_prod and RBAC hard filters

Type: task
Status: resolved
Blocked by: 02

## Scope

Initialize and wire the Qdrant v1.19+ `docsearch_prod` collection with named dense and language-neutral BM25 vectors, Per-Tenant IDF, a selected TurboQuant 4-bit/TQ4 approach, cold and pinned memory tiers, all required payload indexes, and upload hooks for unchanged-file detection and old-version deprecation.

Use `client.query_points()` and enforce database-level RBAC hard filters on `allowed_roles` and `tenant_id`. Resolve quantization and memory-tier tradeoffs in an ADR. Verify that unchanged uploads skip upsert and new versions mark prior chunks as not latest.

## Answer

Week 3 Qdrant hybrid search, lifecycle hooks, and live schema verification are implemented. No Week 3 changes were committed or pushed.

### Evidence

- `.venv\Scripts\python.exe -m pytest -q`: 17 passed, including five live Qdrant v1.20.3/PostgreSQL tests and all 12 PostgreSQL storage lifecycle tests.
- Live `docsearch_prod` checks confirmed the 1024-dimensional cosine dense vector, cold float32 originals (`on_disk=true`), 4-bit TurboQuant pinned in RAM, sparse BM25 IDF, HNSW `payload_m=16` and `m=0`, and all ten indexes. Live search tests used `client.query_points()` and passed unchanged retry, v2 visibility, tenant/role/prefix isolation, RRF, and soft-delete checks.
- Raw REST schema verification via `qdrant_v119_config.py --collection docsearch_raw_schema_check --mode tq4_pinned` succeeded against Qdrant v1.20.3. The accepted quantization shape is top-level `quantization_config.turbo` with `bits: bits4` and `always_ram: true`; prefix index is accepted. The config builder was updated from the rejected/mismatched `turboquant` key to this exact shape.
- License audit: 38 installed distributions scanned; `flagged=[]` for AGPL metadata and MinerU, PyMuPDF/fitz, Marker, and Dify.
- `PYTHONIOENCODING=utf-8 .venv\Scripts\python.exe qdrant_v119_config.py --mock`: all four mock checks passed, including the ten payload indexes and RBAC/prefix filter.
- Review: Standards — no documented policy or license violations found; no prohibited endpoints used. Spec — all requested collection, idempotency, authorization, upload, versioning, and delete contracts are covered. Worktree remains uncommitted for review.
