CREATE TABLE context_starts (
    agent_id TEXT PRIMARY KEY REFERENCES agents(id),
    after_message_id INTEGER NOT NULL CHECK (after_message_id >= 0),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
