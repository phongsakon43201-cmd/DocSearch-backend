# 05: Configure project query defaults and browser access

Type: task
Status: resolved
Blocked by: 03, 04

**What to build:** Project owners and authorized members can configure assistant defaults; queries use these defaults when explicit request values are absent, and browser clients can call the backend from configured origins.

- [x] PostgreSQL stores system prompt, answer language, top-k, threshold, memory enabled, and memory turns per project.
- [x] Project settings GET/PATCH enforces tenant and project access.
- [x] `/v1/query` accepts an optional project and uses its settings as defaults; explicit query values win.
- [x] CORS middleware uses `CORS_ALLOW_ORIGINS` and the specified local development defaults.
- [x] `.env.example` and the Engineer 2 handoff document the CORS and auth configuration and new contracts.
- [x] Live PostgreSQL 17 integration tests cover settings, query defaults, CORS preflight, and updated contracts.

## Answer

Implemented persistent project settings, query retrieval defaults with request overrides, project context forwarding, configured CORS, and environment/handoff documentation. Live PostgreSQL API tests verify settings round-trip, retrieval defaults, and CORS preflight; LLM generation and conversational memory remain outside this Engineer 2 backend.
