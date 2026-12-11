ALTER TABLE documents
    ADD COLUMN IF NOT EXISTS project_id TEXT;

CREATE INDEX IF NOT EXISTS documents_tenant_project_active_idx
    ON documents (tenant_id, project_id)
    WHERE is_deleted = FALSE AND project_id IS NOT NULL;
