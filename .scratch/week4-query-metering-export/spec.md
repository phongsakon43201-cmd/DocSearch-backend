## Problem Statement

Tenants can store and index Documents, but there is no authorized query path, no Cloud SaaS query accounting, and no auditable export of query interactions.

## Solution

Add an authenticated-by-request-context query endpoint that retrieves only authorized latest DocumentChunks, routes tabular questions through DuckDB, abstains when reranker confidence is below threshold, atomically accounts Cloud SaaS usage, and streams safe chat-log CSV exports for tenant administrators.

## User Stories

1. As a tenant user, I want to ask a question over my tenant's Documents so that I can find relevant information.
2. As a tenant user, I want hybrid dense and sparse retrieval so that semantically and lexically relevant chunks can be found.
3. As a tenant administrator, I want every retrieval constrained by tenant, latest-version, role, and optional path filters so that unauthorized information cannot leak.
4. As an operator, I want a session or user affinity hint forwarded to Qdrant so that related searches can benefit from serving locality.
5. As a tenant user, I want tabular questions routed to DuckDB so that CSV/XLSX facts can be answered with structured queries.
6. As a tenant user, I want low-confidence results to produce an explicit abstention so that the system does not invent unsupported answers.
7. As a Cloud SaaS operator, I want requests rejected before retrieval when the monthly query limit is exhausted.
8. As a Cloud SaaS operator, I want one query debited atomically after retrieval and reranking so concurrent requests cannot exceed the limit.
9. As an On-Premise operator, I want a NULL monthly limit to remain unlimited.
10. As an administrator, I want abstentions logged so that knowledge gaps can be audited and measured.
11. As an administrator, I want tenant-scoped chat history exported as CSV with filters and pagination.
12. As an administrator, I want spreadsheet formula-like question and answer cells neutralized so opening the export cannot execute formulas.

## Implementation Decisions

- Migration 002 extends tenant quotas with `plan_type`, nullable `query_limit_monthly`, and `queries_used_month`; it creates tenant-scoped chat history with timestamps, question, answer, dislike, abstention, and score metadata.
- `POST /v1/query` accepts tenant, question, user identity/roles, optional file path prefix, session identity, and result limit. It returns answer, abstention state, confidence metadata, and sources.
- Retrieval uses Qdrant `client.query_points()` with hybrid RRF and database-level hard filters for `tenant_id`, `is_latest=true`, `allowed_roles`, and optional path prefix. `X-Qdrant-Route-Affinity` is derived from session ID, falling back to user ID, at the Qdrant request adapter.
- DuckDB handles tabular query routing using tenant-authorized tabular sources. Other questions use Qdrant retrieval and reranking.
- Below-threshold reranking returns HTTP 200 with answer `ไม่พบในเอกสาร`, `abstained=true`, `top_score`, `threshold`, and `sources=[]`.
- A pre-check rejects an already exhausted Cloud SaaS quota with HTTP 429. Once retrieval and reranking succeed, one query is debited in a transaction after locking the tenant quota row with `SELECT ... FOR UPDATE`; requests that race for the last query are serialized. Valid abstentions are charged. Internal/upstream failures are not charged. NULL limits are unlimited.
- Successful answers and valid abstentions are recorded in chat history. CSV export streams UTF-8 with BOM and columns Date,Dislike,Question,Answer; it accepts date/dislike/limit/offset filters and prefixes formula-leading question/answer values with a single quote.

## Testing Decisions

- Tests exercise public HTTP and adapter seams against local PostgreSQL 17, Qdrant v1.20.3, and DuckDB. Tests assert observed retrieval isolation and behavior, not private helper implementation.
- Cover hybrid RRF and zero cross-tenant, restricted-role, and stale-version leakage; affinity at the Qdrant request seam; tabular routing; abstention shape and logging; concurrent quota enforcement, 5xx non-debit, abstention debit, and unlimited On-Premise; and CSV encoding, filters, pagination, Thai text, and formula neutralization.
- Preserve Week 2 PostgreSQL storage and Week 3 Qdrant live contract tests, including backward-compatible tenant creation defaults.

## Out of Scope

- Authentication and identity-provider integration beyond the request-supplied tenant/user/role context.
- Changing Week 2 storage quota semantics or Week 3 collection/index configuration.
- Adding prohibited AGPL tooling or Dify.

## Further Notes

Core production dependencies must remain MIT/Apache 2.0 except the explicitly allowed external, unmodified LGPL pypff library.
