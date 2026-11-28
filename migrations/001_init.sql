CREATE TABLE schema_version(version INTEGER NOT NULL);
CREATE TABLE oauth_token(token_id INTEGER PRIMARY KEY, account_hash TEXT, scopes TEXT, keyring_ref TEXT,
                         issued_at TEXT, expires_at TEXT);
CREATE TABLE quota_ledger(entry_id INTEGER PRIMARY KEY AUTOINCREMENT, request_id TEXT NOT NULL,
                          endpoint TEXT NOT NULL, units INTEGER NOT NULL, pt_day TEXT NOT NULL, created_at TEXT);
CREATE TABLE request_log(request_id TEXT PRIMARY KEY, tool_name TEXT, est_units INTEGER, actual_units INTEGER,
                         outcome TEXT, created_at TEXT);
CREATE TABLE video_cache(video_id TEXT PRIMARY KEY, json TEXT, etag TEXT, fetched_at TEXT, ttl_s INTEGER);
CREATE TABLE channel_cache(channel_id TEXT PRIMARY KEY, json TEXT, etag TEXT, fetched_at TEXT, ttl_s INTEGER);
CREATE TABLE kv_cache(key TEXT PRIMARY KEY, json TEXT, fetched_at TEXT, ttl_s INTEGER);
CREATE TABLE playlist_proposal(proposal_id TEXT PRIMARY KEY, request_json TEXT, items_hash TEXT, total_s INTEGER,
                               feasible INTEGER, state TEXT, approval_state TEXT DEFAULT 'none',
                               approval_hash TEXT, playlist_id TEXT, created_at TEXT, expires_at TEXT);
CREATE TABLE proposal_item(proposal_id TEXT, pos INTEGER, video_id TEXT, score REAL, duration_s INTEGER,
                            added_ok INTEGER DEFAULT 0, PRIMARY KEY(proposal_id, pos),
                            FOREIGN KEY(proposal_id) REFERENCES playlist_proposal(proposal_id));
CREATE TABLE audit_log(audit_id INTEGER PRIMARY KEY AUTOINCREMENT, event TEXT, proposal_id TEXT, actor TEXT,
                       created_at TEXT);
