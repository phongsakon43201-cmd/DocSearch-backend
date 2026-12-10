## Problem Statement

DocGuru needs a reliable LINE webhook path that acknowledges deliveries quickly, routes each event to the correct tenant, and safely handles retries. Tenant operators also need scoped API keys they can create, inspect without revealing secrets, revoke, and delete.

## Solution

Persist LINE webhook work and API key lifecycle data in PostgreSQL. Verify every webhook using LINE's raw-body HMAC signature, resolve its tenant from the LINE destination mapping, acknowledge valid deliveries immediately, and process media and receipt inspection asynchronously through replaceable adapter interfaces. Expose tenant-scoped job status and API key management endpoints.

## User Stories

1. As a tenant operator, I want to create an API key and see its plaintext once, so that I can configure a client securely.
2. As a tenant operator, I want to list keys using masked prefixes, so that I can identify credentials without exposing them.
3. As a tenant operator, I want to revoke a key without deleting its audit record, so that access stops while its history remains.
4. As a tenant operator, I want to delete a key, so that obsolete credentials can be removed.
5. As an API client, I want missing, invalid, and revoked credentials rejected, so that only active credentials grant access.
6. As an API client, I want scopes checked independently, so that a key can be restricted to its intended capabilities.
7. As a tenant operator, I want successful key use recorded, so that I can see when a credential was last used.
8. As a LINE integration, I want invalid or unverifiable webhook requests rejected, so that forged events cannot enter DocGuru.
9. As a tenant operator, I want a LINE destination mapped to one tenant, so that events cannot cross tenant ownership.
10. As a LINE integration, I want valid deliveries acknowledged immediately, so that slow media fetching and inspection do not cause webhook timeouts.
11. As a LINE integration, I want retries deduplicated by webhook event ID and message ID, so that delivery retries do not trigger duplicate inspection.
12. As a tenant operator, I want asynchronous jobs to fetch LINE media and compute its SHA-256 content hash, so that the inspector receives stable content identity.
13. As a tenant operator, I want receipt inspection behind an adapter, so that Engineer 2 can hand off without embedding OCR or duplicate-receipt AI logic.
14. As a tenant operator, I want to inspect a tenant-scoped job's status and result, so that asynchronous processing is observable.
15. As an operator, I want failures in fetching or inspection recorded on the job, so that failed work can be diagnosed.

## Implementation Decisions

- Add idempotent PostgreSQL DDL for API keys, LINE destination-to-tenant mappings, and webhook jobs. Keys reference tenants; destination IDs are unique; event and message identifiers prevent duplicate processing.
- Store only SHA-256 key hashes, a masked prefix, scopes, revocation time, and last-use time. Return a generated `dg_live_` plaintext secret only from key creation.
- Provide tenant-scoped create, list, soft-revoke, and delete API key operations.
- Verify `X-Line-Signature` as base64 HMAC-SHA256 over the untouched request body with `LINE_CHANNEL_SECRET`, using constant-time comparison. Missing/invalid signatures and an unset secret return 401.
- Resolve a LINE event's tenant by its destination ID from PostgreSQL. A configured fallback mapping/header is allowed only for local single-tenant development.
- Persist each unique event as `QUEUED` and return HTTP 200 before processing. FastAPI BackgroundTasks fetch LINE media through `LineContentFetcher`, compute SHA-256, call `ReceiptInspectorAdapter`, and persist `COMPLETED` plus result JSON or `FAILED` plus an error message.
- Make `ReceiptInspectorAdapter` and `LineContentFetcher` runtime-checkable Protocols. The default HTTPX content adapter calls LINE Content API; the receipt inspector default is a clean stub. Inject adapters through app creation for tests and deployments.
- Keep `/v1/query` compatible with existing callers without credentials. Provide a protected example route and reusable `verify_api_key` / `require_scope` dependencies that return 401 for invalid credentials and 403 for insufficient scope.
- Test through the HTTP endpoints and observable PostgreSQL rows on PostgreSQL 17, with adapter fakes at the agreed seams. Preserve all Week 2–4 and contract tests.
- OCR extraction and duplicate-receipt AI remain outside Engineer 2; no AGPL or Dify dependency is allowed.

## Testing Decisions

- Tests assert externally visible HTTP behavior, database lifecycle outcomes, and adapter handoffs rather than private implementation details.
- Exercise the API key module via create/list/use/revoke/delete endpoints, including one-time reveal, masking, scopes, and authentication status codes.
- Exercise LINE signature verification, immediate acknowledgement, tenant mapping, duplicate delivery behavior, asynchronous success and failure persistence, and adapter Protocol conformance.
- Prior art is the live PostgreSQL 17 FastAPI integration pattern in the storage and Week 4 tests, plus runtime Protocol checks in the adapter contract tests.

## Out of Scope

- Implementing OCR, receipt extraction, or duplicate-receipt AI logic.
- Requiring API key authentication on existing `/v1/query` callers.
- Introducing AGPL tools, Dify, or modifying/embedding LGPL `pypff` source.
- Building an API key UI, rotation scheduler, or LINE webhook retry scheduler.

## Further Notes

Existing Week 2–4 tests must remain passing. Week 5 changes stay uncommitted for review.
