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

## 2. New conversation

`tests/test_conversations.py` (6 tests):

- **Context and history:** after a reset the model receives only the new message.
  History is unchanged and complete, and earlier tool receipts remain.
- **Active runs:** a reset during an active run is refused with `agent_busy` and
  records nothing.
- **Independence:** a reset leaves the model preference as it was, and changing the
  preference leaves the boundary as it was.
- **4B checks:** the selection's preflight estimate drops from over 30,000 to the
  post-boundary size.
- **Full conversation:** it keeps failing with `context_limit` even when the chat
  text says "New conversation" (no boundary is created), and recovers only after the
  operator reset.
- **API:** the endpoint works and persists across an app restart. An unknown agent
  gets 404, a cross-origin request gets 403, and no agent has a tool for it.

The browser test opens the full-history Pip:

- Cancel leaves no boundary.
- Start new conversation shows the divider, and a new message gets a reply with no
  full-conversation error.
- After a reload, the divider and the old messages are still shown. The API history
  has exactly two more rows.

Screenshots in ignored `.local/phase4b1/screenshots` show the divider on desktop and
the header at 390 px wide; the header wraps but does not overflow.

| Check | Result |
| --- | --- |
| pytest Windows / WSL | 186 / 186 passed |
| ruff check, ruff format --check | Passed |
| smoke_api.py | Passed |
| Frontend check, build | Passed |
| Browser Edge / Chromium | 18 / 18 passed |
