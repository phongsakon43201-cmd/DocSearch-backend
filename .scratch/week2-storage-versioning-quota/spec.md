## Problem Statement

DocGuru's storage prototype uses SQLite and does not preserve per-document version history or make concurrent quota changes safe. Tenants need accurate active storage accounting, repeatable content handling, and immediate quota restoration when a document is deleted.

## Solution

Provide PostgreSQL-backed document upload, quota inspection, tenant bootstrap, and soft-delete operations. Preserve immutable version metadata and an auditable storage transaction for every non-zero quota change.

## User Stories

1. As a tenant, I want to upload a supported document so that it becomes active and eligible for embedding.
2. As a tenant, I want unchanged content for the same active document to skip re-embedding so that repeated uploads do not duplicate work or quota use.
3. As a tenant, I want changed content for an existing document to create a new version while retaining prior metadata.
4. As a tenant, I want active storage quota to reflect only active documents so that my available capacity is accurate.
5. As a tenant, I want deletion to restore capacity immediately and leave an auditable refund record.
6. As a tenant, I want the same file identifier re-uploaded after deletion to become a new active version and require embedding.
7. As a tenant, I want concurrent uploads and deletions to preserve quota limits and avoid duplicate refunds.
8. As an operator, I want unsupported file types and missing resources to produce stable HTTP errors.

## Implementation Decisions

- TenantQuota tracks `storage_used_bytes` for active documents; replacements apply `new_size - old_size`, and deletion refunds the active size.
- DocumentVersion holds immutable metadata and history. StorageTransaction records every non-zero charge delta and quota refund.
- SHA-256 equality skips embedding only for the same tenant and file identifier while its Document is active. A soft-deleted Document re-upload increments its version and returns `EMBED_REQUIRED`.
- PostgreSQL operations lock TenantQuota before Document within one transaction. A conditional soft-delete returning the active size is the sole source of the refund amount; quota updates are clamped at zero.
- The HTTP interface supports tenant bootstrap, multipart document upload, document soft-delete, and quota lookup. Supported extensions are `.txt`, `.docx`, `.csv`, `.xlsx`, `.pdf`, and `.pst`; maximum upload size is 100 MiB.
- Routes are `POST /v1/tenants` (`tenant_id`, `storage_limit_bytes`), `POST /v1/tenants/{tenant_id}/documents` (multipart `file_id` and `file`), `DELETE /v1/tenants/{tenant_id}/documents/{file_id}`, and `GET /v1/tenants/{tenant_id}/quota`.
- Unsupported extensions return 415, missing tenants/documents return 404, oversized bodies return 413, and malformed requests return 400.
- StorageTransaction amounts are signed: positive values charge quota and negative values refund it.

### PostgreSQL schema

```sql
CREATE TABLE tenant_quotas (
    tenant_id TEXT PRIMARY KEY,
    storage_limit_bytes BIGINT NOT NULL CHECK (storage_limit_bytes >= 0),
    storage_used_bytes BIGINT NOT NULL DEFAULT 0 CHECK (
        storage_used_bytes >= 0 AND storage_used_bytes <= storage_limit_bytes
    )
);

CREATE TABLE documents (
    tenant_id TEXT NOT NULL REFERENCES tenant_quotas(tenant_id),
    file_id TEXT NOT NULL,
    filename TEXT NOT NULL,
    content_hash CHAR(64) NOT NULL,
    current_version INTEGER NOT NULL CHECK (current_version >= 1),
    size_bytes BIGINT NOT NULL CHECK (size_bytes >= 0),
    is_deleted BOOLEAN NOT NULL DEFAULT FALSE,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, file_id)
);

CREATE TABLE document_versions (
    tenant_id TEXT NOT NULL,
    file_id TEXT NOT NULL,
    version INTEGER NOT NULL CHECK (version >= 1),
    filename TEXT NOT NULL,
    content_hash CHAR(64) NOT NULL,
    size_bytes BIGINT NOT NULL CHECK (size_bytes >= 0),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, file_id, version),
    FOREIGN KEY (tenant_id, file_id) REFERENCES documents(tenant_id, file_id)
);

CREATE TABLE storage_transactions (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    tenant_id TEXT NOT NULL REFERENCES tenant_quotas(tenant_id),
    file_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    amount_bytes BIGINT NOT NULL CHECK (amount_bytes <> 0),
    kind TEXT NOT NULL CHECK (kind IN ('CHARGE', 'REFUND')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    FOREIGN KEY (tenant_id, file_id, version)
        REFERENCES document_versions(tenant_id, file_id, version)
);
```

Quota-changing requests lock TenantQuota before Document and keep the lock scope, active-document update, version creation, and transaction record in one PostgreSQL transaction. Every quota mutation must preserve `0 <= storage_used_bytes <= storage_limit_bytes`; deletion obtains its refund size only from the conditional update that changes one active Document to deleted.

## Testing Decisions

- Test observable behavior through FastAPI's public HTTP interface with a real local PostgreSQL database, not mocks or private methods.
- Verify upload, same-content skip, changed-content versioning, extension rejection, deletion refund, deleted-file re-upload, concurrent double-delete, and concurrent near-limit uploads.
- There are no prior PostgreSQL integration tests in the repository; the SQLite prototype is prior behavioral context, not a suitable concurrency test seam.

## Out of Scope

- Binary parsing, text extraction, embedding execution, and object storage.
- Query metering, API key management, and the later Engineer 2 milestones.
- Any AGPL tool or Dify introduction.

## Further Notes

The async HTTP interface is backed by asyncpg and the local PostgreSQL service is added only to the Windows compose override.
