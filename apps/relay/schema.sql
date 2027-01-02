-- NEXUS Store-and-Forward Mobile Command Relay Schema (Cloudflare D1)
-- Zero AI models and zero vault secrets stored in the cloud.

CREATE TABLE IF NOT EXISTS command_queue (
  id TEXT PRIMARY KEY,
  device_id TEXT NOT NULL,
  command_text TEXT NOT NULL,
  payload_enc INTEGER NOT NULL DEFAULT 0,
  nonce TEXT,
  status TEXT NOT NULL CHECK (
    status IN ('queued', 'claimed', 'running', 'completed', 'blocked', 'failed', 'expired', 'needs_desktop')
  ),
  priority INTEGER NOT NULL DEFAULT 0,
  expires_at TEXT NOT NULL,
  claimed_by TEXT,
  claimed_at TEXT,
  result_summary TEXT,
  result_enc INTEGER NOT NULL DEFAULT 0,
  result_nonce TEXT,
  attachment_file_id TEXT,
  attachment_filename TEXT,
  attachment_size_bytes INTEGER,
  attachment_enc INTEGER NOT NULL DEFAULT 0,
  attachment_nonce TEXT,
  provider TEXT,
  decision_route TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  finished_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_command_queue_status_created
  ON command_queue (status, created_at);

CREATE TABLE IF NOT EXISTS desktop_heartbeat (
  desktop_id TEXT PRIMARY KEY,
  status TEXT NOT NULL,
  active_model TEXT,
  vram_mb INTEGER NOT NULL DEFAULT 0,
  last_seen_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS file_transfers (
  id TEXT PRIMARY KEY,
  filename TEXT NOT NULL,
  content_type TEXT NOT NULL,
  size_bytes INTEGER NOT NULL,
  enc INTEGER NOT NULL DEFAULT 0,
  nonce TEXT,
  expires_at TEXT NOT NULL,
  created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_file_transfers_expires
  ON file_transfers (expires_at);
