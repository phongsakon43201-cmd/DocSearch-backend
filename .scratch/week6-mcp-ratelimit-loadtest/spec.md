## Problem Statement

DocGuru needs a tenant-safe MCP entry point for external agents, request rate limits that remain effective when Valkey is unavailable, and support for common Markdown and HTML uploads. Operators need concrete evidence that the Week 6 stack remains correct under concurrent traffic.

## Solution

Expose `search_knowledge_base` through authenticated HTTP MCP endpoints backed by the existing QueryService and RoleAccessFilter. Enforce a Valkey 8 atomic sliding-window limiter for API-key traffic, with a warning-logged in-memory sliding-window fallback during Valkey failures. Support `.md`, `.html`, and `.htm` as uploadable document types, while leaving content extraction to Engineer 1. Provide reference clients and a concurrency load harness.

## User Stories

1. As an API client, I want to list MCP tools over HTTP, so that I can discover available capabilities.
2. As an API client, I want to call `search_knowledge_base`, so that I can search tenant-authorized knowledge.
3. As an API client, I want to use JSON-RPC 2.0 `tools/list` and `tools/call`, so that standard MCP clients can interoperate.
4. As a tenant operator, I want missing, invalid, or revoked keys rejected, so that only active credentials can search.
5. As a tenant operator, I want query scope enforced, so that keys cannot exceed their granted capability.
6. As a tenant operator, I want key tenant ownership enforced against the request tenant, so that one tenant cannot search another tenant's data.
7. As a user, I want MCP searches routed through QueryService, so that metering and retrieval behavior remain consistent.
8. As a user, I want role and tenant hard filters applied to MCP search, so that unauthorized DocumentChunks never appear.
9. As an operator, I want Valkey to atomically enforce sliding-window limits, so concurrent requests cannot evade limits.
10. As an API client, I want limit, remaining, and reset headers on rate-limited requests, so that I can pace requests.
11. As an API client, I want Retry-After on 429 responses, so that I know when to retry.
12. As an operator, I want requests to continue through an in-memory limiter when Valkey is down, so that authentication and RBAC protected endpoints remain available.
13. As an operator, I want fallback mode surfaced in a response header and warning log, so that degraded operation is observable.
14. As a tenant operator, I want Markdown and HTML documents accepted, so that common knowledge sources can be stored.
15. As a tenant operator, I want same-content retries to skip re-embedding, so that duplicate uploads do not create redundant versions or charges.
16. As a tenant operator, I want deletion to refund storage immediately, so that freed capacity is available without delay.
17. As an integrator, I want minimal Voicebot, Event Stream, and PitchSmith examples, so that I can understand the HTTP contracts.
18. As an operator, I want load results at concurrency 10, 25, and 50, so that I can evaluate latency and errors on the local stack.

## Implementation Decisions

- Provide `GET /mcp/tools`, `POST /mcp/tools/call`, and `POST /mcp` with JSON-RPC 2.0 `tools/list` and `tools/call`; expose only `search_knowledge_base`.
- Return JSON-RPC 2.0 error envelopes for parse, invalid request/params, and unknown-method failures; preserve HTTP 401/403/429 for authentication, tenant, scope, and rate-limit denials.
- Return tool invocations as standard MCP `CallToolResult` values containing text content, structured query data, and `isError: false`.
- Require `X-API-Key` with `query` scope on all MCP endpoints. Return 401 for absent, invalid, or revoked keys; 403 for insufficient scope or when the key's `tenant_id` differs from the request tenant.
- Route searches through `QueryService.query()` and preserve its tenant and role hard filtering, metering, and retrieval behavior. Do not reproduce Engineer 1 AI/OCR/Text-to-SQL logic.
- Do not accept role claims from an MCP caller. Until a trusted identity-to-role mapping exists, MCP passes an empty role set to QueryService and therefore exposes only public chunks.
- Use `valkey/valkey:8-alpine` in local compose with port 6379 and healthcheck. Use `redis>=5.0` as the MIT Redis-protocol client.
- A deep RateLimiter module owns atomic Valkey Lua ZSET sliding-window decisions and in-memory fallback behavior. On Valkey connection failures/timeouts, log a warning and apply the in-memory sliding window while preserving API-key authentication and RBAC.
- Apply rate limiting to `/v1/query` whenever an API key is supplied, and require authentication plus rate limiting for `/mcp/*`.
- Rate-limited responses carry `X-RateLimit-Limit`, `X-RateLimit-Remaining`, and `X-RateLimit-Reset`; 429 responses also carry `Retry-After`. Fallback responses carry `X-RateLimit-Backend: memory-fallback`.
- Add `.md`, `.html`, and `.htm` to supported upload extensions. Do not add extraction or parsing logic for these types.
- Provide reference HTTP clients for Voicebot, Event Stream, and PitchSmith and an asyncio/httpx load script for concurrency levels 10, 25, and 50.
- Preserve the existing Week 2–5 contracts and the commercial license policy; do not add AGPL/Dify/SSPL packages or alter the production-oriented compose memory/GPU configuration.

## Testing Decisions

- Tests assert public HTTP behavior, upload lifecycle and quota outcomes, query authorization outcomes, and client-visible rate-limit decisions.
- Primary seams are FastAPI HTTP endpoints backed by live PostgreSQL 17, Qdrant v1.20.3, and Valkey 8, plus the RateLimiter interface for deterministic failure fallback checks.
- Verify uploads of all added extensions, SHA-256 `SKIP_REEMBED`, and immediate QuotaRefund; verify MCP authentication/scope/tenant checks and that results respect RoleAccessFilter. Load requests retrieve a known indexed document so latency includes actual retrieval results.
- Verify atomic limiter behavior and standard headers, then simulate Valkey failure and verify fallback headers and continued auth/RBAC enforcement.
- Run existing Week 2–5 integration tests unchanged. Prior art is the live-stack HTTP integration pattern in storage, query, and API-key tests.

## Out of Scope

- Markdown/HTML parsing, OCR, embeddings, or extraction behavior, which remain Engineer 1's responsibility.
- Any duplicate AI/OCR/Text-to-SQL pipeline inside MCP.
- AGPL tools, Dify, SSPL/RSAL Redis images, or modifications to external LGPL pypff.
- Changes to DGX production Qdrant 16G limit or GPU services.

## Further Notes

The load script records exact p50/p95/p99 latency and error rate for each concurrency level. Investigate and fix only if p95 retrieval latency exceeds 200ms or unexpected error rates spike.
