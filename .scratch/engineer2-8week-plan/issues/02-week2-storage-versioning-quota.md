# Week 2: Storage, SHA-256, versioning, and quota refund

Type: task
Status: resolved
Blocked by: 01

## Scope

Productionize `storage_versioning_quota.py` with PostgreSQL schemas and upload/delete APIs for supported document types, SHA-256 deduplication, file versioning, and immediate GB quota refund on deletion. Resolve and record entity definitions and atomic quota/refund behavior before implementation. Verify concurrent deletion/refund and unchanged-file embedding skip behavior.

Suggested workflow from `ENGINEER2_AGENT_PLAYBOOK.md`: grill with domain docs, write a spec and vertical tickets, implement test-first, then review.

## Answer

Week 2 was implemented against PostgreSQL 17 using the async FastAPI interface and a local PostgreSQL integration database.

### Evidence

- Test command: `.venv\Scripts\python.exe -m pytest -q tests/test_storage_versioning_quota_pg.py`
- Result: `12 passed in 1.98s` (12 PostgreSQL-backed API integration tests).
- PostgreSQL startup: `docker compose -f docker-compose.yml -f docker-compose.local.yml up -d postgres`; the container reported `Up ... (healthy)` on port 5432.
- Compose validation: `docker compose -f docker-compose.yml -f docker-compose.local.yml config --services` listed `docling-serve`, `postgres`, and `qdrant`; the base compose file was not changed.
- License audit: 38 installed distributions scanned; `flagged=[]` for AGPL license metadata, MinerU, PyMuPDF/fitz, Marker, and Dify. Added packages: `asyncpg 0.32.0` (Apache-2.0), `python-multipart 0.0.34` (Apache-2.0), and `pytest-asyncio 1.5.0` (Apache-2.0).
- Starter-kit mock checks all passed: `qdrant_v119_config.py --mock`, `pst_extractor.py --mock --out-dir ./tmp_pst`, `storage_versioning_quota.py --mock`, and `line_webhook_mcp_stub.py --mock`. The generated `tmp_pst` output is ignored by Git.
- `git diff --check` completed without whitespace errors.

### Review summary

- Standards review: no blocking documented-standard violations or actionable code smells found; dependencies honor the requested license constraints and PostgreSQL is confined to the local compose override. The reviewer noted the spec/tickets and roadmap navigation spans two `.scratch` directories, but the roadmap issue links the decisions and this is not a standards violation.
- Spec review: the reviewer caught a zero-byte quota inconsistency; the API and storage module now accept zero limits and the PostgreSQL integration test confirms positive uploads are rejected without changing usage. Upload, active-version quota, SHA-256 skip, immutable version history, immediate exact refund, soft-delete re-upload version increment, error handling, and concurrent lock-order invariants are implemented and covered.
- Follow-up review confirmed the zero-limit finding is resolved with no adjacent issue.
- No blocking findings remain. Changes are intentionally left uncommitted for review.

