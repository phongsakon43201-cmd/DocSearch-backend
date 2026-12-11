ALTER TABLE project_settings
    ALTER COLUMN threshold SET DEFAULT 0.30;

UPDATE project_settings
SET threshold = 0.30
WHERE threshold = 0.01;
