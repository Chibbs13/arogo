-- Keep measured usage IDs and calibration records while removing the zero-only money column.
DROP INDEX provider_calls_by_prompt;
ALTER TABLE provider_calls RENAME TO previous_provider_calls;
CREATE TABLE provider_calls (
    id INTEGER PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES runs(id),
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    request_id TEXT NOT NULL,
    input_tokens INTEGER NOT NULL CHECK (input_tokens >= 0),
    output_tokens INTEGER NOT NULL CHECK (output_tokens >= 0),
    cost_nanos INTEGER NOT NULL DEFAULT 0 CHECK (cost_nanos >= 0),
    estimated_input_tokens INTEGER,
    duration_ms INTEGER,
    prompt_key TEXT,
    context_first_id INTEGER,
    context_last_id INTEGER,
    context_count INTEGER,
    estimate_basis TEXT CHECK (estimate_basis IS NULL OR estimate_basis IN ('conservative','calibrated')),
    usage_details TEXT
);
INSERT INTO provider_calls
SELECT id, run_id, provider, model, request_id, input_tokens, output_tokens, 0,
       estimated_input_tokens, duration_ms, prompt_key, context_first_id,
       context_last_id, context_count, estimate_basis, NULL
FROM previous_provider_calls;
DROP TABLE previous_provider_calls;
CREATE INDEX provider_calls_by_prompt ON provider_calls(prompt_key, id);
ALTER TABLE model_preferences ADD COLUMN provider TEXT
    CHECK (provider IS NULL OR provider IN ('openai','anthropic'));
CREATE TABLE spending_policy (
    id INTEGER PRIMARY KEY CHECK (id=1),
    limit_nanos INTEGER NOT NULL DEFAULT 0 CHECK (limit_nanos>=0),
    revision INTEGER NOT NULL DEFAULT 0,
    suspended INTEGER NOT NULL DEFAULT 0 CHECK (suspended IN (0,1))
);
INSERT INTO spending_policy(id) VALUES (1);
CREATE TABLE cloud_authorizations (
    agent_id TEXT PRIMARY KEY REFERENCES agents(id),
    provider TEXT NOT NULL CHECK (provider IN ('openai','anthropic')),
    model TEXT NOT NULL,
    profile_digest TEXT NOT NULL,
    price_revision TEXT NOT NULL,
    active INTEGER NOT NULL CHECK (active IN (0,1))
);
CREATE TABLE spending_decisions (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL,
    agent_id TEXT REFERENCES agents(id),
    decision TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE TRIGGER spending_decision_immutable BEFORE UPDATE ON spending_decisions
BEGIN SELECT RAISE(ABORT,'Spending decisions are immutable'); END;
CREATE TRIGGER spending_decision_retained BEFORE DELETE ON spending_decisions
BEGIN SELECT RAISE(ABORT,'Spending decisions are retained'); END;
CREATE TABLE cloud_attempts (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES runs(id),
    step INTEGER NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    price TEXT NOT NULL,
    input_bound INTEGER NOT NULL,
    output_bound INTEGER NOT NULL,
    reserved_nanos INTEGER NOT NULL CHECK (reserved_nanos>=0),
    actual_nanos INTEGER CHECK (actual_nanos>=0),
    status TEXT NOT NULL CHECK (status IN ('reserved','sent','settled','uncertain','released')),
    request_id TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    UNIQUE (run_id, step)
);
