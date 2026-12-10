# Engineer 2 — Eight-Week Wayfinder Map

## Destination

Complete the eight Engineer 2 Backend & Infra milestones documented in `README_ENGINEER2.md` and `ENGINEER2_AGENT_PLAYBOOK.md`; Weeks 1–4 are completed and Week 5 is the next milestone.

## Notes

- Source of scope: `README_ENGINEER2.md` and `ENGINEER2_AGENT_PLAYBOOK.md`.
- Follow the repository's strict commercial license policy in `AGENTS.md`.
- Local Windows uses `docker-compose.local.yml` with CPU-only Qdrant capped at 4G; the DGX Spark base `docker-compose.yml` retains Qdrant's 16G limit and GPU services.
- Work the milestone tickets in order unless their dependency edges are deliberately revised.

## Decisions so far

- [Week 1: License, infrastructure, and PST extraction](issues/01-week1-license-infra-pst.md): Python dependencies and license audit, local CPU-only Qdrant, and all mock/import checks completed; Qdrant v1.20.3 returned readyz 200 and pypff imported successfully.
- [Week 2: Storage, SHA-256, versioning, and quota refund](issues/02-week2-storage-versioning-quota.md): PostgreSQL 17 storage API implemented with tenant-scoped immutable version history, active-version quota accounting, transactional ledger entries, per-document SHA-256 skip behavior, quota-first row locks, and conditional single-refund delete. Evidence: 12 PostgreSQL integration tests passed; 38-package license audit flagged none; all four starter-kit `--mock` checks passed. Decision details: [ADR 0001](../../docs/adr/0001-atomic-quota-refund-and-sha256-dedup.md).
- [Week 3: Qdrant hybrid search and RBAC](issues/03-week3-qdrant-rbac.md): live Qdrant v1.20.3 `docsearch_prod` schema, QdrantClient adapter, `query_points()` hybrid RRF with tenant/role/latest/path filters, deterministic IDs, unchanged retry skip, upsert-before-deprecation versioning, and soft-delete lifecycle hooks completed. Evidence: 17 full-suite tests passed; raw REST and typed client schema forms verified; 38-distribution audit had `flagged=[]`; Qdrant mock passed. Decision details: [ADR 0002](../../docs/adr/0002-qdrant-tq4-pinned-and-upload-idempotency.md).
- [Week 4: Query pipeline, metering, and chat-log export](issues/04-week4-query-metering-export.md): `/v1/query` uses hybrid retrieval with tenant, role, latest-version, and optional path hard filters; forwards Qdrant route affinity; routes CSV candidates through DuckDB; returns and logs low-confidence abstentions; and enforces Cloud SaaS monthly limits with a pre-check and quota-row lock after retrieval. On-Premise NULL limits remain unlimited. Chat-log export streams UTF-8 CSV with BOM, filters/pagination, Thai text, and spreadsheet formula neutralization. Evidence: 25 full-suite tests passed; 38-distribution audit `flagged=[]`; all four starter-kit mocks passed.
- [Week 5: LINE webhook and API keys](issues/05-week5-line-webhook-api-keys.md): Strict raw-body HMAC-SHA256 verification, PostgreSQL LINE destination tenant mapping, tenant-scoped event/message deduplication, immediate acknowledgement with BackgroundTasks processing, SHA-256 media identity, inspector/fetcher Protocol seams, job status, and scoped API key CRUD completed. Evidence: full suite **38 passed in 41.87s** against live PostgreSQL 17 and Qdrant; all four starter-kit `--mock` commands exited 0 with `PYTHONIOENCODING=utf-8`; no AGPL/Dify additions or source references in the Week 5 diff. A host-wide license listing contains pre-existing global PyMuPDF (AGPL-3.0-or-commercial), absent from `requirements.txt` and not used by Week 5. Standards review: 0 documented-standard breaches; Spec review: 0 open gaps after correcting tenant-scoped deduplication.

## Not yet specified

- Week 5 LINE webhook and API-key security details are resolved; OCR and duplicate-receipt AI remain outside Engineer 2.
- Week 6 MCP schema, Redis rate-limit behavior, and load-test details.
- Week 7 live environment credentials/endpoints and evaluation datasets.
- Week 8 air-gapped bundle layout, operational policies, and maintenance cadence.

## Out of scope

- Introducing AGPL tools (including MinerU, PyMuPDF, or Marker) or Dify into the production stack.
- Modifying or embedding the source of the external LGPL `libpff-python` library.

