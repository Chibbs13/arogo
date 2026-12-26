-- The finished run that a lesson run learns from; at most one active or succeeded lesson each.
ALTER TABLE runs ADD COLUMN learned_from TEXT REFERENCES runs(id);
CREATE UNIQUE INDEX one_lesson_per_run ON runs(learned_from)
WHERE learned_from IS NOT NULL AND status IN ('running', 'succeeded');
