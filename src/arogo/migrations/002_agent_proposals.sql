CREATE TABLE agent_proposals (
    id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL UNIQUE,
    config TEXT NOT NULL,
    created_by TEXT NOT NULL REFERENCES agents(id),
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'rejected')),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    decided_at TEXT
);
