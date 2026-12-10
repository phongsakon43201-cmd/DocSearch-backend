# 03: Expose tenant-safe MCP knowledge search

**Type:** task
**What to build:** Authenticated MCP clients can discover and invoke `search_knowledge_base` through direct HTTP routes or standard JSON-RPC 2.0 requests.
**Blocked by:** 02
**Status:** resolved

- [x] `GET /mcp/tools`, `POST /mcp/tools/call`, and `POST /mcp` support the locked HTTP and JSON-RPC contracts.
- [x] MCP requires a valid `query`-scope API key and applies rate limiting.
- [x] Key/request tenant mismatches return 403; missing, invalid, and revoked keys return 401; insufficient scope returns 403.
- [x] Search calls `QueryService.query()` and retains tenant and RoleAccessFilter enforcement.
- [x] MCP remains available under Valkey failure through the authenticated fallback limiter.
- [x] JSON-RPC protocol failures return standard error envelopes while auth and rate-limit denials retain required HTTP status codes.
- [x] Tool calls return standard MCP CallToolResult content, structured query data, and an explicit success flag.


- [x] Caller-supplied role claims cannot grant access to restricted DocumentChunks.


## Answer
All requested HTTP endpoints and JSON-RPC methods are available, with standard MCP CallToolResult successes and JSON-RPC error envelopes. Authentication, query scope, tenant equality, and rate limits are enforced; search uses QueryService and its hard filters. MCP does not trust caller-supplied role claims and uses an empty role set until a trusted identity-to-role mapping exists.
