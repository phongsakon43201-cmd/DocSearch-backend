# Week 5: LINE webhook, receipt deduplication, and API key CRUD

Type: task
Status: resolved
Blocked by: 04

## Scope

Add signed, tenant-resolved LINE webhook intake with persisted idempotent asynchronous media jobs and adapter-based receipt inspection handoff. Build scoped API key create/list/revoke/delete endpoints with one-time plaintext reveal, hashed storage, and masked list output.

OCR extraction and duplicate-receipt AI remain outside Engineer 2.

## Answer

Implemented the Week 5 spec and four vertical tracer-bullet tickets in `.scratch/week5-line-webhook-api-keys/`. PostgreSQL migration 003 adds API keys, LINE destination mappings, and tenant-scoped idempotent webhook jobs. LINE requests require a valid raw-body HMAC-SHA256 signature; media work is acknowledged, queued, processed through injectable `LineContentFetcher` / `ReceiptInspectorAdapter` Protocols, and recorded as `COMPLETED` or `FAILED`. API key CRUD stores SHA-256 hashes, reveals `dg_live_` plaintext once, returns masked prefixes, and supports scope verification and revocation.

Evidence: `python -m pytest -q` => **38 passed in 41.87s** on the live PostgreSQL 17 and Qdrant stack. All four README starter-kit commands (`qdrant_v119_config.py`, `pst_extractor.py`, `storage_versioning_quota.py`, and `line_webhook_mcp_stub.py` with `--mock`) exited 0 under `PYTHONIOENCODING=utf-8`. No Week 5 dependency or source reference introduces AGPL/Dify; however, the host-wide `pip-licenses` scan found pre-existing global `pymupdf 1.28.2` licensed AGPL-3.0-or-commercial, which is not listed in `requirements.txt` and was not introduced or used by this change. Solo Standards review found no documented-standard breach; Spec review found all requested contracts implemented. A tenant-global deduplication collision found during review was corrected to tenant-scoped uniqueness and covered by an integration test.

## Files

- Created: `.scratch/week5-line-webhook-api-keys/spec.md` and four issue tickets.
- Created: `migrations/003_line_webhook_api_keys.sql`, `src/docguru_backend/api_key_service.py`, `src/docguru_backend/line_webhook_service.py`, and `tests/test_week5_line_webhook_api_keys.py`.
- Modified: `src/docguru_backend/api.py` and `src/docguru_backend/storage_service.py`.
- No commit or push was made; Week 5 changes remain in the working tree.
