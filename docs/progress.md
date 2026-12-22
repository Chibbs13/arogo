# Development progress

`main` is `ef1c229` (Phase 4C). Phase 5A is on the pushed branch `phase5a`.

## Direction (accepted 2026-12-21)

Hybrid architecture: persistent agents and one engine loop, controlled privileged
host tools, and sandboxed general execution. Order of work:

1. Close Phase 5A and merge (operator approval required).
2. Capability benchmark with repeated-run pass rates as the release gate.
3. Context compaction instead of the hard `context_limit` stop.
4. Execution limits that allow real multistep work.
5. Risk-tiered approvals; grant digests that ignore description prose.
6. Persistent per-agent sandbox workspace.
7. Delegation, then scheduling, then skill evolution.

Billing, model routing and token calibration are frozen: maintained, not extended.
Paid inference stays at $0. Major architectural changes and merges need approval.

## Current milestone: close Phase 5A

Done: no-effect edit conflicts, CRLF edits and malformed arguments return to the
model; redundant `file_verify` removed (operator decision). Every acceptance task
has passed live with local `qwen3:4b`; single full runs score 9–10/11 because of
model variance (see `phase5a-verification.md`, Phase 5A.4 follow-up).

Open:

- Push `phase5a`, confirm CI, merge (approved by the operator on green CI).
- WSL Chromium needs `libnspr4` (system package) before WSL browser tests can run.

## Agent settings (branch `settings`, PR pending)

Every agent's About panel, master included, now edits purpose, personality,
instructions and run limits, and adds approved skills, alongside the existing model,
tool and cloud controls. Live check (`frontend/tests/settings.live.spec.ts`, real
`qwen3:4b`, disposable data, $0): master and a newly created specialist edited in the
UI; the next reply used the new instructions, limits and model.

Next: reject unverified completion claims with execution evidence, then a narrow
correction of the Ollama token overestimate.

## Merged in PR #1 (`3990159`)

- Context compaction: full histories leave out their oldest runs instead of failing.
  `long_conversation` 0/3 → 3/3.
- Execution budgets: defaults 20 steps / 20 tool calls / 600 s; no master ceiling.
  Not the failing constraint on the benchmark (`multi_file_repair` 0/3 before and
  after: the model claimed tests passed without running them).
- Stored agents, including the real master, keep their old limits until the operator
  changes them; settings in the UI are the next item.

Next: agent settings in the frontend (model, instructions, tools, skills, limits)
for every agent including the master, reusing existing APIs.

## Capability benchmark (branch `benchmark`, included in `compaction`)

Approved ahead of compaction and limits. `--repeat` aggregates pass rates, tokens,
time, tool calls and failure categories. Baseline on the merged architecture with
`qwen3:4b`: **89/109 task attempts (81.7%)**; see [benchmark.md](benchmark.md).
At temperature 0, repeats in one session are not independent; compare changes back
to back in one session. Only one model size is installed (operator decision).

The real application database was backed up (`.local/benchmark/backup/`, verified
identical and trial-migrated) and then migrated 7 → 9 by a normal launch; all
pre-existing rows are preserved.
