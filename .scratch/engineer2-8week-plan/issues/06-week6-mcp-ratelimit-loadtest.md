# Week 6: MCP, Valkey rate limiting, load testing, and reference clients

Type: task
Status: resolved
Blocked by: 05

## Scope

Expose tenant-safe MCP `search_knowledge_base` over HTTP and JSON-RPC 2.0, add Valkey-backed API-key sliding-window limits with an in-memory failure fallback, support Markdown/HTML document uploads, provide three reference clients, and record c=10/25/50 load evidence.

## Answer

Implemented the Week 6 spec and four tickets in `.scratch/week6-mcp-ratelimit-loadtest/`. MCP requires an active `query`-scope key, rate-limits all MCP routes, enforces key/request tenant equality, and delegates search to `QueryService.query()` so tenant and RoleAccessFilter rules remain in force. `/v1/query` remains open without a key and applies query scope, tenant match, and rate limits when a key is supplied. Valkey 8 provides the atomic Lua ZSET sliding window; connection failures fall back to an in-memory sliding window with warning logging and `X-RateLimit-Backend: memory-fallback`. Upload support includes `.md`, `.html`, and `.htm` without adding extraction logic.

### Verification

- Full suite: `.venv\Scripts\python.exe -m pytest -q` => **51 passed in 79.41s** (38 Week 2–5 tests preserved; 11 Week 6 tests).
- Local stack: `docker compose -f docker-compose.yml -f docker-compose.local.yml up -d valkey`; `docker compose ... ps valkey` => `valkey/valkey:8-alpine`, **healthy**, port 6379.
- Load harness: `.venv\Scripts\python.exe scripts/load_test_week6.py`; PostgreSQL 17, Qdrant 1.20.3, and Valkey 8 all connected. End-to-end `/v1/query` latency and errors:

| Concurrency | p50 | p95 | p99 | Error rate |
| ---: | ---: | ---: | ---: | ---: |
| 10 | 166.156 ms | 175.623 ms | 175.948 ms | 0.00% (0/10) |
| 25 | 237.668 ms | 268.048 ms | 272.677 ms | 0.00% (0/25) |
| 50 | 461.772 ms | 539.537 ms | 565.868 ms | 0.00% (0/50) |

Each benchmark request retrieved the known indexed document. Diagnosis found avoidable database serialization: on-premise queries no longer lock the quota row, and API-key verification throttles `last_used_at` writes to once per minute. Stage probes kept Qdrant around 8–61 ms; final end-to-end p95 is 175.623 ms at c=10, 268.048 ms at c=25, and 539.537 ms at c=50 (0% errors). Results vary across repeated local runs; p95 remains above 200 ms at c=25 and c=50 in this run.
- `.venv` metadata audit: `scanned=39 flagged=[]` for AGPL, SSPL, RSAL, Dify, MinerU, PyMuPDF/fitz, and Marker.
- Four UTF-8 starter-kit mocks exited 0: Qdrant config, PST extraction, storage/quota, and LINE/MCP stub.
- Review summary: Standards review found no documented breaches; the repeated standalone client request setup is a possible Duplicated Code smell, judged intentional because the examples exercise different contracts. Spec review findings for JSON-RPC errors and MCP CallToolResult shape were fixed and verified; p95 remains above 200 ms at c=25 and c=50 and is explicitly reported for follow-up.

### Files

- Created: `.scratch/week6-mcp-ratelimit-loadtest/spec.md`, four issue tickets, the feature map, rate-limiter and MCP modules, three reference clients, the load harness, and Week 6 integration tests.
- Modified: local compose override, requirements, API key verification, query quota/metering path, API routes, and supported document extensions.
- No commit or push was made; Week 6 changes remain in the working tree.





