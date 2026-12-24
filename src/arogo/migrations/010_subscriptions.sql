-- Allow the subscription providers. SQLite cannot widen a CHECK in place; rows are copied as is.
ALTER TABLE model_preferences RENAME TO previous_model_preferences;
CREATE TABLE model_preferences (
    agent_id TEXT PRIMARY KEY REFERENCES agents(id),
    mode TEXT NOT NULL CHECK (mode IN ('profile', 'auto', 'model')),
    model TEXT CHECK (model IS NULL OR length(model) BETWEEN 1 AND 128),
    provider TEXT CHECK (provider IS NULL OR provider IN ('openai','anthropic','claude','codex')),
    CHECK ((mode = 'model') = (model IS NOT NULL))
);
INSERT INTO model_preferences(agent_id, mode, model, provider)
SELECT agent_id, mode, model, provider FROM previous_model_preferences;
DROP TABLE previous_model_preferences;
ALTER TABLE cloud_authorizations RENAME TO previous_cloud_authorizations;
CREATE TABLE cloud_authorizations (
    agent_id TEXT PRIMARY KEY REFERENCES agents(id),
    provider TEXT NOT NULL CHECK (provider IN ('openai','anthropic','claude','codex')),
    model TEXT NOT NULL,
    profile_digest TEXT NOT NULL,
    price_revision TEXT NOT NULL,
    active INTEGER NOT NULL CHECK (active IN (0,1))
);
INSERT INTO cloud_authorizations(agent_id, provider, model, profile_digest, price_revision, active)
SELECT agent_id, provider, model, profile_digest, price_revision, active
FROM previous_cloud_authorizations;
DROP TABLE previous_cloud_authorizations;
