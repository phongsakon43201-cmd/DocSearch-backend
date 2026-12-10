# Week 3: Qdrant docsearch_prod and RBAC hard filters

Type: task
Status: blocked
Blocked by: 02

## Scope

Initialize and wire the Qdrant v1.19+ `docsearch_prod` collection with named dense and language-neutral BM25 vectors, Per-Tenant IDF, a selected TurboQuant 4-bit/TQ4 approach, cold and pinned memory tiers, all required payload indexes, and upload hooks for unchanged-file detection and old-version deprecation.

Use `client.query_points()` and enforce database-level RBAC hard filters on `allowed_roles` and `tenant_id`. Resolve quantization and memory-tier tradeoffs in an ADR. Verify that unchanged uploads skip upsert and new versions mark prior chunks as not latest.
