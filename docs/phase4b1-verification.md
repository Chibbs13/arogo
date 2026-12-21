# Phase 4B.1 verification: conversation and runtime refinements

Verified on 2026-12-20, extending `1df3f56`. Each change below is a separate commit.
"Full checks" means:

- `pytest` on native Windows Python 3.12 and WSL Python 3.14;
- `ruff check` and `ruff format --check`;
- `scripts/smoke_api.py`;
- frontend check (tsc and ESLint) and build;
- browser tests in Windows Edge and Linux Chromium (WSL).

## 1. Accurate `context_limit` message

A new browser fixture (`--full`) gives Pip a 75 KB history, over its 64 KiB context.
`conversation.spec.ts` sends a message and checks the alert says the conversation is
full and points to the header, never "try a shorter or simpler request". The same
message appears after a reload, from the durable run error.

| Check | Result |
| --- | --- |
| pytest Windows / WSL | 180 / 180 passed |
| ruff check, ruff format --check | Passed |
| smoke_api.py | Passed |
| Frontend check, build | Passed |
| Browser Edge / Chromium | 17 / 17 passed |
