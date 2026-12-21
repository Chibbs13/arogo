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

## 3. Calibrated input-token estimate

### Prompt-cache precondition (live, Ollama 0.40.22, `qwen3:4b`)

`.local/token-calibration/cache_probe.py` sent a cold request, the same request again,
a request extending the cached prefix, and the extended request cold:

| Variant | Cold | Repeated | Extended prefix | Extended, cold |
| --- | --- | --- | --- | --- |
| Plain | 635 | 635 (7 ms vs 127 ms) | 658 (12 ms) | 658 (139 ms) |
| Tools and thinking | 754 | 754 (9 ms vs 160 ms) | 777 (13 ms) | 777 (149 ms) |

The cache was clearly hit (prompt time fell about 15×), but `prompt_eval_count` never
dropped below the full prompt size. Calibration was therefore built.

### Tests

`tests/test_calibration.py` (7 tests) uses a fake provider that reports full-prompt
counts. It covers:

- the exact formula: measured base plus added bytes plus 128 per added message;
- the same value in the selection record and in history's usage summary;
- tool steps calibrating from the previous step;
- a base containing 8 KB of earlier thinking staying an upper bound once that thinking
  is no longer sent;
- every fallback: a different model, a new digest, changed tools, an activated skill
  (an inactive one still calibrates), a new conversation, the first step after an
  escalation, and a provider without `prompt_revision`;
- failed runs never serving as a base;
- an under-estimate still failing the run with `token_limit`.

Three migration tests now expect schema 7.

### Live measurements: the Phase 4B tasks repeated

These ran the real engine in-process against Ollama with isolated data. For every call
the old formula was computed on the same request beside the new estimate.

| Task (calls) | Old estimate per call | New estimate (basis) | Actual input tokens | Outcome |
| --- | --- | --- | --- | --- |
| Euclid simple (1) | 1,403 | 1,403 (no base yet) | 42 | succeeded |
| Euclid moderate (1) | 1,953 | 635 (calibrated) | 80 | succeeded |
| Euclid complex (1) | 2,747 | 917 (calibrated) | 197 | succeeded |
| Tally tool (2) | 1,738 / 3,893 | 1,738 (no base) / 2,434 (calibrated) | 236 / 747 | succeeded |
| Arogo creation (3) | 7,418 / 15,404 / 28,180 | 7,418 / 9,540 / 15,917 | 1,511 / 3,098 / 6,019 | succeeded |

The Phase 4B record, from different runs with the old code, showed the same pattern:
Arogo creation summed to 48,005 estimated against 9,942 actual.

### Live long-chat check

Euclid then received twelve notes of about 4 KB each, each asking for a one-word reply.
First-step figures:

| Note | Old estimate | New estimate | Actual |
| --- | --- | --- | --- |
| 1 | 8,800 | 6,293 | 1,401 |
| 6 | 31,040 | 8,704 | 4,916 |
| 7 | **35,488** | 9,407 | 5,619 |
| 12 | **57,730** | 12,924 | 9,136 |

From note 7 the old estimate exceeds the 32,768-token cap, so the old code would have
stopped each run with `token_limit` before calling the model. All twelve runs succeeded
with calibration, and every new estimate stayed above the actual count.

| Check | Result |
| --- | --- |
| pytest Windows / WSL | 193 / 193 passed |
| ruff check, ruff format --check | Passed |
| smoke_api.py | Passed |
| Frontend check, build | Passed |
| Browser Edge / Chromium | 18 / 18 passed |

**Not verified:** behaviour on other Ollama versions, and models other than `qwen3:4b`.

## Deterministic skill revision order (separate commit)

During change 4's checks, `test_revisions_persist_version_and_deduplicate` failed once
in six full WSL runs. It is a Phase 4A test, and the cause was a same-millisecond
`created_at` tie between two revisions. A new test forces identical timestamps: it
failed before the fix and passes after it. Five consecutive full WSL runs then passed.

## 4. Stop

`tests/test_stop.py` (5 tests) runs the real API against a provider that blocks until
stopped. A blocked run that was not cancelled would hang its test for 60 seconds. They
pass in about half a second.

- **Stop:** a stopped run returns `409 cancelled` and is recorded as `cancelled`, with
  exactly one model request. A second Stop gets `no_active_run`, and the agent then
  answers normally.
- **No escalation:** in automatic mode a stop records no escalation and makes no
  further request.
- **During an escalated step:** after `small` → `large` escalated, stopping during
  `large` cancels the run with exactly the two requests.
- **During a tool:** the tool executed once and its receipt ended `failed`, with no
  replay.
- **Boundaries:** chat text saying "Stop the run now" does not stop anything. An
  unknown agent gets 404 and a cross-origin stop gets 403.

The browser test holds a reply in progress with the fixture's pause file:

- Stop replaces Send, and clicking it shows "This reply was stopped. Nothing was
  retried."
- The run is `cancelled` with no provider call recorded, and no new run appears
  afterwards.
- The next message is answered.

| Check | Result |
| --- | --- |
| pytest Windows / WSL | 199 / 199 passed (WSL also five consecutive runs) |
| ruff check, ruff format --check | Passed |
| smoke_api.py | Passed |
| Frontend check, build | Passed |
| Browser Edge / Chromium | 19 / 19 passed |

**Live check (`qwen3:4b`, isolated data).** A 2,000-word essay request was stopped
after 3 seconds.

- The send returned `409 cancelled` at 3.0 s.
- The run is `cancelled` with no provider call recorded and no escalation.
- The next question was answered correctly in 1.8 s, so the model was not left busy.

**Not verified:** whether Ollama immediately frees GPU work for a cancelled request
beyond that timing.
