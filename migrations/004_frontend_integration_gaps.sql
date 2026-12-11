ALTER TABLE documents
    ADD COLUMN IF NOT EXISTS allowed_roles TEXT[] NOT NULL DEFAULT ARRAY['employee']::TEXT[],
    ADD COLUMN IF NOT EXISTS project_id TEXT;

ALTER TABLE chat_history
    ADD COLUMN IF NOT EXISTS project_id TEXT;

CREATE TABLE IF NOT EXISTS users (
    user_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS users_email_lower_idx ON users (lower(email));

CREATE TABLE IF NOT EXISTS projects (
    project_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id TEXT NOT NULL REFERENCES tenant_quotas(tenant_id) ON DELETE CASCADE,
    owner_user_id UUID NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    visibility TEXT NOT NULL DEFAULT 'private' CHECK (visibility IN ('private', 'shared')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS projects_tenant_owner_idx ON projects (tenant_id, owner_user_id);

CREATE TABLE IF NOT EXISTS tenant_members (
    tenant_id TEXT NOT NULL REFERENCES tenant_quotas(tenant_id) ON DELETE CASCADE,
    email TEXT NOT NULL,
    user_id UUID REFERENCES users(user_id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK (role IN ('owner', 'admin', 'manager', 'employee', 'viewer')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, email)
);
CREATE UNIQUE INDEX IF NOT EXISTS tenant_members_user_idx
    ON tenant_members (tenant_id, user_id) WHERE user_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS project_settings (
    project_id UUID PRIMARY KEY REFERENCES projects(project_id) ON DELETE CASCADE,
    system_prompt TEXT NOT NULL DEFAULT '',
    answer_language TEXT NOT NULL DEFAULT 'en',
    top_k INTEGER NOT NULL DEFAULT 10 CHECK (top_k BETWEEN 1 AND 100),
    threshold DOUBLE PRECISION NOT NULL DEFAULT 0.30 CHECK (threshold BETWEEN 0 AND 1),
    memory_enabled BOOLEAN NOT NULL DEFAULT FALSE,
    memory_turns INTEGER NOT NULL DEFAULT 0 CHECK (memory_turns >= 0),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
