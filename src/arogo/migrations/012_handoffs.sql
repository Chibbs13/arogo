-- One task Arogo proposed for one existing agent. Nothing runs until the operator approves it;
-- everything after approval is derived from the linked run.
CREATE TABLE handoffs (
    id TEXT PRIMARY KEY,
    source_run TEXT NOT NULL UNIQUE REFERENCES runs(id),
    agent_id TEXT NOT NULL REFERENCES agents(id),
    goal TEXT NOT NULL,
    expected_result TEXT NOT NULL,
    workspace TEXT REFERENCES tool_resources(id),
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'declined')),
    approved TEXT,
    digest TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    decided_at TEXT,
    accepted_at TEXT
);
-- The run that carries out a handoff, at most once ever.
ALTER TABLE runs ADD COLUMN handoff_id TEXT REFERENCES handoffs(id);
CREATE UNIQUE INDEX one_run_per_handoff ON runs(handoff_id) WHERE handoff_id IS NOT NULL;
-- An Arogo run that looks at a returned result; at most one active or succeeded each.
ALTER TABLE runs ADD COLUMN reviews_handoff TEXT REFERENCES handoffs(id);
CREATE UNIQUE INDEX one_review_per_handoff ON runs(reviews_handoff)
WHERE reviews_handoff IS NOT NULL AND status IN ('running', 'succeeded');
