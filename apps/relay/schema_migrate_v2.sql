-- Upgrade migration for existing NEXUS Relay D1 databases (v1 -> v2)
ALTER TABLE command_queue ADD COLUMN result_enc INTEGER NOT NULL DEFAULT 0;
ALTER TABLE command_queue ADD COLUMN result_nonce TEXT;
ALTER TABLE command_queue ADD COLUMN attachment_file_id TEXT;
ALTER TABLE command_queue ADD COLUMN attachment_filename TEXT;
ALTER TABLE command_queue ADD COLUMN attachment_size_bytes INTEGER;
ALTER TABLE command_queue ADD COLUMN attachment_enc INTEGER NOT NULL DEFAULT 0;
ALTER TABLE command_queue ADD COLUMN attachment_nonce TEXT;

ALTER TABLE file_transfers ADD COLUMN enc INTEGER NOT NULL DEFAULT 0;
ALTER TABLE file_transfers ADD COLUMN nonce TEXT;
