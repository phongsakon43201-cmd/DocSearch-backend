CREATE TABLE IF NOT EXISTS tenant_quotas (
    tenant_id TEXT PRIMARY KEY,
    storage_limit_bytes BIGINT NOT NULL CHECK (storage_limit_bytes >= 0),
    storage_used_bytes BIGINT NOT NULL DEFAULT 0 CHECK (storage_used_bytes >= 0),
    CHECK (storage_used_bytes <= storage_limit_bytes)
);

CREATE TABLE IF NOT EXISTS documents (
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

CREATE TABLE IF NOT EXISTS document_versions (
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

CREATE TABLE IF NOT EXISTS storage_transactions (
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

CREATE INDEX IF NOT EXISTS storage_transactions_tenant_created_idx
    ON storage_transactions (tenant_id, created_at);
