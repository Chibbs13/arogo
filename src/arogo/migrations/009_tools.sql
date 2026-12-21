ALTER TABLE tool_receipts RENAME TO previous_tool_receipts;
CREATE TABLE tool_receipts (
    id INTEGER PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES runs(id),
    call_id TEXT NOT NULL,
    tool TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN
        ('running','succeeded','failed','denied','interrupted','cancelled','uncertain')),
    result TEXT,
    version TEXT,
    digest TEXT,
    effects TEXT NOT NULL DEFAULT 'none',
    arguments TEXT,
    resources TEXT,
    dispatched_at TEXT,
    finished_at TEXT,
    UNIQUE(run_id, call_id)
);
INSERT INTO tool_receipts(id,run_id,call_id,tool,status,result)
SELECT id,run_id,call_id,tool,status,result FROM previous_tool_receipts;
DROP TABLE previous_tool_receipts;
CREATE TABLE tool_resources (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL CHECK(kind IN ('workspace','http','mcp')),
    config TEXT NOT NULL,
    digest TEXT NOT NULL,
    active INTEGER NOT NULL CHECK(active IN (0,1))
);
CREATE TABLE tool_grant_proposals (
    id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL REFERENCES agents(id),
    config TEXT NOT NULL,
    previous_config TEXT NOT NULL,
    digest TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','rejected')),
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    decided_at TEXT
);
CREATE TRIGGER tool_proposal_content BEFORE UPDATE OF config,previous_config,digest,agent_id ON tool_grant_proposals
BEGIN SELECT RAISE(ABORT,'Tool proposals are immutable'); END;
CREATE TABLE knowledge (
    id INTEGER PRIMARY KEY,
    agent_id TEXT NOT NULL REFERENCES agents(id),
    key TEXT NOT NULL,
    content TEXT NOT NULL,
    source TEXT NOT NULL,
    run_id TEXT NOT NULL REFERENCES runs(id),
    revision INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    UNIQUE(agent_id,key)
);
CREATE VIRTUAL TABLE knowledge_fts USING fts5(content,content='knowledge',content_rowid='id');
CREATE TRIGGER knowledge_insert AFTER INSERT ON knowledge BEGIN
    INSERT INTO knowledge_fts(rowid,content) VALUES(new.id,new.content);
END;
CREATE TRIGGER knowledge_update AFTER UPDATE ON knowledge BEGIN
    INSERT INTO knowledge_fts(knowledge_fts,rowid,content) VALUES('delete',old.id,old.content);
    INSERT INTO knowledge_fts(rowid,content) VALUES(new.id,new.content);
END;
CREATE TABLE executions (
    id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL REFERENCES agents(id),
    run_id TEXT NOT NULL REFERENCES runs(id),
    resource_id TEXT NOT NULL REFERENCES tool_resources(id),
    status TEXT NOT NULL,
    output TEXT NOT NULL DEFAULT '',
    return_code INTEGER,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
