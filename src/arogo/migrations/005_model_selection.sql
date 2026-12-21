CREATE TABLE model_preferences (
    agent_id TEXT PRIMARY KEY REFERENCES agents(id),
    mode TEXT NOT NULL CHECK (mode IN ('profile', 'auto', 'model')),
    model TEXT CHECK (model IS NULL OR length(model) BETWEEN 1 AND 128),
    CHECK ((mode = 'model') = (model IS NOT NULL))
);
ALTER TABLE runs ADD COLUMN selection TEXT;
ALTER TABLE provider_calls ADD COLUMN estimated_input_tokens INTEGER;
ALTER TABLE provider_calls ADD COLUMN duration_ms INTEGER;
