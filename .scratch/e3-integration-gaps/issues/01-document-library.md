# 01: Browse tenant documents and storage

Type: task
Status: resolved
Blocked by: None

**What to build:** Tenant users can browse the active document library and see current storage usage, while uploads retain the access roles assigned to each document.

- [x] `GET /v1/tenants/{tenant_id}/documents` returns paginated active non-deleted document metadata and tenant storage usage/limit.
- [x] Upload accepts and persists `allowed_roles`, defaulting to `employee`.
- [x] PostgreSQL schema adds document `allowed_roles` and optional `project_id` and chat history `project_id`.
- [x] Live PostgreSQL 17 integration tests verify the route, pagination, deleted-document exclusion, quota totals, and uploaded roles.

## Answer

Implemented the authenticated document list with quota totals and pagination, persisted upload roles and project association, and synchronized explicit role changes to the active Qdrant payload even when content is unchanged. Live PostgreSQL API tests cover metadata, deleted-row filtering, and role changes.
