CREATE TABLE skill_revisions (
    skill_id TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK (revision BETWEEN 1 AND 999999),
    draft TEXT NOT NULL,
    digest TEXT NOT NULL CHECK (length(digest) = 64),
    created_by TEXT NOT NULL REFERENCES agents(id),
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'rejected')),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    decided_at TEXT,
    PRIMARY KEY (skill_id, revision),
    UNIQUE (skill_id, digest)
);
CREATE TRIGGER skill_revision_content_immutable
BEFORE UPDATE OF skill_id, revision, draft, digest, created_by, created_at ON skill_revisions
BEGIN SELECT RAISE(ABORT, 'skill revision content is immutable'); END;
CREATE TRIGGER skill_revision_decided_once
BEFORE UPDATE OF status, decided_at ON skill_revisions WHEN OLD.status <> 'pending'
BEGIN SELECT RAISE(ABORT, 'skill revision decision is final'); END;
CREATE TRIGGER skill_revision_retained BEFORE DELETE ON skill_revisions
BEGIN SELECT RAISE(ABORT, 'skill revisions are retained'); END;
CREATE TABLE skill_assignments (
    id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL REFERENCES agents(id),
    skill_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    created_by TEXT NOT NULL REFERENCES agents(id),
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'rejected')),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    decided_at TEXT,
    FOREIGN KEY (skill_id, revision) REFERENCES skill_revisions(skill_id, revision)
);
CREATE UNIQUE INDEX one_pending_assignment
ON skill_assignments(agent_id, skill_id, revision) WHERE status = 'pending';
ALTER TABLE runs ADD COLUMN skills TEXT;
