-- A review that led to no live revision can be followed by another. Whether one may start is
-- decided in the transaction that starts it; one_running_per_agent still allows one at a time.
DROP INDEX one_review_per_handoff;
CREATE INDEX reviews_by_handoff ON runs(reviews_handoff) WHERE reviews_handoff IS NOT NULL;
