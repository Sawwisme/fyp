-- Run once before restarting the backend. No pet records are deleted.
ALTER TABLE pets ADD COLUMN is_archived BOOLEAN NOT NULL DEFAULT FALSE;
