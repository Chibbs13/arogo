-- Prompt shape and context range of each provider call, for calibrated estimates.
ALTER TABLE provider_calls ADD COLUMN prompt_key TEXT;
ALTER TABLE provider_calls ADD COLUMN context_first_id INTEGER;
ALTER TABLE provider_calls ADD COLUMN context_last_id INTEGER;
ALTER TABLE provider_calls ADD COLUMN context_count INTEGER;
ALTER TABLE provider_calls ADD COLUMN estimate_basis TEXT
    CHECK (estimate_basis IS NULL OR estimate_basis IN ('conservative', 'calibrated'));
CREATE INDEX provider_calls_by_prompt ON provider_calls(prompt_key, id);
