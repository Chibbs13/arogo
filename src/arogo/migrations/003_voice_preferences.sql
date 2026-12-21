CREATE TABLE voice_preferences (
    agent_id TEXT PRIMARY KEY REFERENCES agents(id),
    voice_uri TEXT CHECK (voice_uri IS NULL OR length(voice_uri) BETWEEN 1 AND 512),
    auto_read INTEGER NOT NULL DEFAULT 0 CHECK (auto_read IN (0, 1))
);
