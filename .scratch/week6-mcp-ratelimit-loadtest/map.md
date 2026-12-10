# Week 6: MCP, Valkey rate limiting, and load evidence

## Destination

Deliver tenant-safe MCP search, API-key rate limiting that survives Valkey outages, additional document upload types, reference clients, and measured concurrency behavior.

## Notes

- Source spec: `spec.md`; implementation tickets: `issues/01` through `issues/04`.
- Locked policy requires `valkey/valkey:8-alpine` and MIT/Apache/BSD dependencies, with external unmodified LGPL pypff as the sole exception.
- MCP search uses `QueryService.query()` and does not trust caller-supplied roles. Without a trusted identity-to-role mapping, MCP sees public chunks only.
- Markdown/HTML extraction remains Engineer 1's responsibility.

## Decisions so far

- [Document extensions](issues/01-document-extensions.md): `.md`, `.html`, `.htm` upload through existing SHA-256 deduplication, version, and quota-refund behavior; no extraction code added.
- [API-key rate limiting](issues/02-api-key-rate-limits.md): Valkey Lua ZSET sliding window, `redis` MIT client, rate headers, and warned in-memory fallback; API-key `last_used_at` writes are minute-throttled to avoid a hot-row write on every request.
- [MCP search](issues/03-mcp-search.md): direct HTTP endpoints and JSON-RPC 2.0 require query scope, strict tenant equality, and rate limits; search delegates to QueryService and uses an empty role set for untrusted MCP callers.
- [Clients and load evidence](issues/04-clients-load-evidence.md): three reference clients; concurrency requests retrieve a known indexed Qdrant document using PostgreSQL 17, Qdrant 1.20.3, and Valkey 8.

## Not yet specified

- A trusted identity-to-role mapping for MCP clients.
- The local-stack end-to-end p95 remains above 200 ms at c=25 and c=50 after the diagnosed database serialization fixes; further performance work is a follow-up.

## Out of scope

- Markdown/HTML text extraction, OCR, or duplicate receipt AI.
- Duplicating Engineer 1's AI/OCR/Text-to-SQL logic.
- AGPL, Dify, SSPL/RSAL Redis, or changing production compose memory/GPU settings.
