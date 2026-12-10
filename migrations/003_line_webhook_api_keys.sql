CREATE TABLE IF NOT EXISTS api_keys (
    key_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id TEXT NOT NULL REFERENCES tenant_quotas(tenant_id) ON DELETE CASCADE,
    key_hash CHAR(64) NOT NULL UNIQUE,
    key_prefix TEXT NOT NULL,
    scopes TEXT[] NOT NULL DEFAULT ARRAY['query']::TEXT[],
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    revoked_at TIMESTAMPTZ,
    last_used_at TIMESTAMPTZ,
    CHECK (cardinality(scopes) > 0),
    CHECK (scopes <@ ARRAY['query', 'ingest', 'admin']::TEXT[])
);

CREATE INDEX IF NOT EXISTS api_keys_tenant_created_idx
    ON api_keys (tenant_id, created_at DESC);

CREATE TABLE IF NOT EXISTS line_channels (
    destination_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL REFERENCES tenant_quotas(tenant_id) ON DELETE CASCADE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS line_webhook_jobs (
    job_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id TEXT NOT NULL REFERENCES tenant_quotas(tenant_id) ON DELETE CASCADE,
    webhook_event_id TEXT,
    message_id TEXT,
    media_type TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'QUEUED'
        CHECK (status IN ('QUEUED', 'COMPLETED', 'FAILED')),
    result_json JSONB,
    error_message TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (webhook_event_id IS NOT NULL OR message_id IS NOT NULL)
);

ALTER TABLE line_webhook_jobs
    DROP CONSTRAINT IF EXISTS line_webhook_jobs_webhook_event_id_key;
ALTER TABLE line_webhook_jobs
    DROP CONSTRAINT IF EXISTS line_webhook_jobs_message_id_key;

CREATE INDEX IF NOT EXISTS line_webhook_jobs_tenant_created_idx
    ON line_webhook_jobs (tenant_id, created_at DESC);

CREATE UNIQUE INDEX IF NOT EXISTS line_webhook_jobs_tenant_event_idx
    ON line_webhook_jobs (tenant_id, webhook_event_id) WHERE webhook_event_id IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS line_webhook_jobs_tenant_message_idx
    ON line_webhook_jobs (tenant_id, message_id) WHERE message_id IS NOT NULL;
