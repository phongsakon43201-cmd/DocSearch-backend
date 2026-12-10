ALTER TABLE tenant_quotas
    ADD COLUMN IF NOT EXISTS plan_type TEXT NOT NULL DEFAULT 'cloud';

ALTER TABLE tenant_quotas
    ADD COLUMN IF NOT EXISTS query_limit_monthly BIGINT;

ALTER TABLE tenant_quotas
    ADD COLUMN IF NOT EXISTS queries_used_month BIGINT NOT NULL DEFAULT 0;

ALTER TABLE tenant_quotas
    ADD COLUMN IF NOT EXISTS query_month DATE NOT NULL DEFAULT date_trunc('month', now())::date;

DO $$ BEGIN
    ALTER TABLE tenant_quotas ADD CONSTRAINT tenant_quotas_plan_type_check
        CHECK (plan_type IN ('cloud', 'on_premise'));
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

DO $$ BEGIN
    ALTER TABLE tenant_quotas ADD CONSTRAINT tenant_quotas_query_limit_check
        CHECK (query_limit_monthly IS NULL OR query_limit_monthly >= 0);
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

DO $$ BEGIN
    ALTER TABLE tenant_quotas ADD CONSTRAINT tenant_quotas_queries_used_check
        CHECK (queries_used_month >= 0);
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

CREATE TABLE IF NOT EXISTS chat_history (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    tenant_id TEXT NOT NULL REFERENCES tenant_quotas(tenant_id),
    user_id TEXT,
    session_id TEXT,
    question TEXT NOT NULL,
    answer TEXT NOT NULL,
    dislike BOOLEAN NOT NULL DEFAULT FALSE,
    abstained BOOLEAN NOT NULL DEFAULT FALSE,
    top_score DOUBLE PRECISION,
    threshold DOUBLE PRECISION,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS chat_history_tenant_created_idx
    ON chat_history (tenant_id, created_at DESC, id DESC);
