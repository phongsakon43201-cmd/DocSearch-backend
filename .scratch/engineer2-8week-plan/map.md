# Engineer 2 — Eight-Week Wayfinder Map

## Destination

Complete the eight Engineer 2 Backend & Infra milestones documented in `README_ENGINEER2.md` and `ENGINEER2_AGENT_PLAYBOOK.md`; Weeks 1–8 are completed.

## Notes

- Source of scope: `README_ENGINEER2.md` and `ENGINEER2_AGENT_PLAYBOOK.md`.
- Follow the repository's strict commercial license policy in `AGENTS.md`.
- Local Windows uses `docker-compose.local.yml` with CPU-only Qdrant capped at 4G; the DGX Spark base `docker-compose.yml` retains Qdrant's 16G limit and GPU services.
- Work the milestone tickets in order unless their dependency edges are deliberately revised.
- Week 7 locked scope is Eval #4 RBAC and Eval #5 speed/vector RAM/cost. PageIndex remains out-of-band research and is not part of the production MVP benchmark.

## Decisions so far

- [Week 1: License, infrastructure, and PST extraction](issues/01-week1-license-infra-pst.md): Python dependencies and license audit, local CPU-only Qdrant, and all mock/import checks completed; Qdrant v1.20.3 returned readyz 200 and pypff imported successfully. Evidence: 35 distributions scanned with `flagged=[]`; all four starter-kit `--mock` checks passed with UTF-8 output; DuckDB returned `[(1,)]`; Qdrant used the 4G local limit and no GPU device requests.
- [Week 2: Storage, SHA-256, versioning, and quota refund](issues/02-week2-storage-versioning-quota.md): PostgreSQL 17 storage API implemented with tenant-scoped immutable version history, active-version quota accounting, transactional ledger entries, per-document SHA-256 skip behavior, quota-first row locks, and conditional single-refund delete. Evidence: 12 PostgreSQL integration tests passed; 38-package license audit flagged none; all four starter-kit mocks passed. Decision details: [ADR 0001](../../docs/adr/0001-atomic-quota-refund-and-sha256-dedup.md).
- [Week 3: Qdrant hybrid search and RBAC](issues/03-week3-qdrant-rbac.md): live Qdrant v1.20.3 `docsearch_prod` schema, QdrantClient adapter, hybrid RRF with tenant/role/latest/path filters, deterministic IDs, unchanged retry skip, upsert-before-deprecation versioning, and soft-delete lifecycle hooks completed. Evidence: 17 full-suite tests passed; raw REST and typed client schema forms verified; 38-package audit had `flagged=[]`; Qdrant mock passed. Decision details: [ADR 0002](../../docs/adr/0002-qdrant-tq4-pinned-and-upload-idempotency.md).
- [Week 4: Query pipeline, metering, and chat-log export](issues/04-week4-query-metering-export.md): `/v1/query` uses hybrid retrieval with tenant, role, latest-version, and optional path hard filters; forwards Qdrant route affinity; routes CSV candidates through DuckDB; returns and logs low-confidence abstentions; and enforces Cloud SaaS monthly limits with pre-check and quota-row lock after retrieval. On-Premise NULL limits remain unlimited. Chat-log export streams UTF-8 CSV with BOM, filters/pagination, Thai text, and spreadsheet formula neutralization. Evidence: 25 full-suite tests passed; 38-distribution audit `flagged=[]`; all four starter-kit mocks passed.
- [Week 5: LINE webhook, receipt deduplication, and API keys](issues/05-week5-line-webhook-api-keys.md): raw-body HMAC-SHA256 verification, PostgreSQL LINE destination tenant mapping, tenant-scoped event/message deduplication, immediate acknowledgement with BackgroundTasks processing, SHA-256 media identity, inspector/fetcher Protocol seams, job status, and scoped API key CRUD completed. Evidence: full suite 38 passed in 41.87s against PostgreSQL 17 and Qdrant; all four starter-kit `--mock` commands exited 0 with `PYTHONIOENCODING=utf-8`; no AGPL/Dify additions. A host-wide license scan found pre-existing global PyMuPDF (AGPL-3.0-or-commercial), absent from `requirements.txt` and unused in Week 5.
- [Week 6: MCP, Valkey rate limiting, load testing, and clients](issues/06-week6-mcp-ratelimit-loadtest.md): HTTP and JSON-RPC MCP require query scope, enforce key tenant equality, return standard MCP CallToolResult values, and call QueryService/RoleAccessFilter; Valkey 8 Lua sliding-window limiting falls back to an in-memory window; `.md`, `.html`, and `.htm` are supported; Voicebot, Event Stream, and PitchSmith clients and a seeded-document load harness were added. Evidence: **51 passed in 79.41s**; Valkey 8 healthy; `.venv` license audit `scanned=39 flagged=[]`; four UTF-8 starter-kit mocks passed. Load p50/p95/p99 at c=10: 166.156/175.623/175.948 ms, c=25: 237.668/268.048/272.677 ms, c=50: 461.772/539.537/565.868 ms; error rate 0% at all levels. End-to-end p95 remains above 200 ms at c=25 and c=50 in the final run after reducing measured database serialization points; repeated local results vary, and the c=50 bottleneck remains a follow-up.
- [Week 7: Live Eval 4/5 RBAC and performance/cost evaluation](issues/07-week7-live-evaluation-pageindex.md): Eval #4 (37/37 blocked, 0 leaks) and Eval #5 latency (c=1 p95 37.270 ms, c=10 p95 127.221 ms) passed; Option 1 accepted the verified 87.5% vector payload reduction (`81.92 MB -> 10.24 MB`) plus 45.00% live `VmRSS` reduction at 20,000-vector local dev scale (~130 MB fixed Qdrant/HNSW overhead amortizes out at production scale on DGX Spark). See the [report](../../docs/reports/eval4_eval5_report.md) and [primary outputs](../../results/).
- [Week 8: DGX Spark air-gapped bundle and maintenance](issues/08-week8-dgx-spark-airgapped.md): bundle tooling, Compose profiles, paired PostgreSQL/Qdrant backups, 30-day orphan-index cleanup, weekly optimization/drift audit, installer wizard, and contract handoff are implemented. The core bundle omits the AMD64 PaddleOCR-VL image by default; an ARM64 image can be staged and included explicitly. See [ADR 0003](../../docs/adr/0003-airgapped-bundle-backup-and-maintenance.md) and [.scratch/week8-dgx-spark-airgapped/spec.md](../week8-dgx-spark-airgapped/spec.md).
  - [Ticket 01](../week8-dgx-spark-airgapped/issues/01-bundle.md): Package versioned offline artifacts; checksums expose edits and missing files.
  - [Ticket 02](../week8-dgx-spark-airgapped/issues/02-production-stack.md): Pin production services and opt-in GPU/OCR profiles while retaining the Windows override.
  - [Ticket 03](../week8-dgx-spark-airgapped/issues/03-maintenance.md): Preview cleanup, preserve relational history, optimize Qdrant, and audit drift.
  - [Ticket 04](../week8-dgx-spark-airgapped/issues/04-operator-handoff.md): Gate installation, verify paired backups, and index the frozen integration seams.

## Not yet specified

- None for the eight Engineer 2 milestones.

## Out of scope

- Introducing AGPL tools (including MinerU, PyMuPDF, or Marker) or Dify into the production stack.
- Modifying or embedding the source of external LGPL `libpff-python`.
