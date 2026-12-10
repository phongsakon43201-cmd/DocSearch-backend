# Week 4: Query pipeline, metering, and chat log export

Type: task
Status: blocked
Blocked by: 03

## Scope

Build the `/v1/query` retrieval pipeline with hybrid RRF, required RBAC and `is_latest=True` hard filters, `X-Qdrant-Route-Affinity`, DuckDB tabular routing, a reranker abstention gate, query-based metering, and chat-history CSV export with Date, Dislike, Question, and Answer fields.

Resolve quota debit timing, refusal response shape, and CSV pagination. Verify RBAC isolation, affinity propagation, query metering, and export integrity.
