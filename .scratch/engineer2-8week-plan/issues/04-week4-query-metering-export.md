# Week 4: Query pipeline, metering, and chat log export

Type: task
Status: resolved
Blocked by: 03

## Scope

Build the `/v1/query` retrieval pipeline with hybrid RRF, required RBAC and `is_latest=True` hard filters, `X-Qdrant-Route-Affinity`, DuckDB tabular routing, a reranker abstention gate, query-based metering, and chat-history CSV export with Date, Dislike, Question, and Answer fields.

Resolve quota debit timing, refusal response shape, and CSV pagination. Verify RBAC isolation, affinity propagation, query metering, and export integrity.

## Answer

Week 4 query retrieval, quota enforcement, abstention logging, and streamed CSV export are implemented. Changes remain uncommitted for review.

### Evidence

- Full live suite: 25 passed, including the Week 2 PostgreSQL tests, Week 3 Qdrant v1.20.3 tests, and Week 4 PostgreSQL/Qdrant/DuckDB tests.
- Week 4 integration coverage verifies hybrid RRF through `query_points()`, tenant/role/latest hard-filter isolation, session and user route-affinity headers, DuckDB CSV routing, abstention response and audit logging, concurrent Cloud SaaS quota enforcement, no debit on Qdrant failure, On-Premise unlimited use, and monthly quota rollover.
- CSV export uses a PostgreSQL cursor-backed `StreamingResponse` with UTF-8 BOM, Thai text preservation, date/dislike filters, pagination, and formula neutralization for `=`, `+`, `-`, and `@` question/answer values.
- License audit: 38 installed distributions scanned; `flagged=[]` for AGPL license metadata and MinerU, PyMuPDF/fitz, Marker, and Dify package names.
- All four starter-kit mock checks passed with `PYTHONIOENCODING=utf-8`: Qdrant config, PST extraction, storage/versioning/quota, and LINE/MCP stubs.
- Two-axis self-review found no blocking issue; `git diff --check` and `compileall` passed. The review ran in this worker context because the dispatch prohibited helper workers.
