# Development progress

`main` is `5375c88`. Development resumed 2026-12-22.

## Direction (accepted 2026-12-21)

Hybrid architecture: persistent agents and one engine loop, controlled privileged
host tools, and sandboxed general execution. Billing, model routing and token
calibration are frozen. Paid inference stays at $0. Merges and major architectural
changes need operator approval. The next product milestone: create a software
engineering agent, select its model, authorize its workspace, and have it produce a
working software artifact on its own.

## Done and merged

- Phase 5A tools and acceptance fixes (`55b5d09`).
- PR #1 (`3990159`): repeated-run benchmark; context compaction (`long_conversation`
  0/3 → 3/3); practical default budgets without a master ceiling. Baseline 89/109
  task attempts; see [benchmark.md](benchmark.md).
- PR #2 (`416548e`): settings for every agent, master included: instructions, limits
  and approved skills, beside the existing model, tool and cloud controls. Verified
  live with `qwen3:4b`.
- PR #3 (`8e055b7`): completion evidence from receipts and an operator-set
  verification command per agent. Merged after a compatibility review (no schema
  change; a copy of the real database loads with history, evidence and run details)
  and green CI.
- PR #4 (`5375c88`): the four permission simplifications (registration is the host
  grant, prose-free grant digests carried forward, startup isolation check that fails
  closed, grouped Read/Write/Execute workspace access). See
  [permissions-verification.md](permissions-verification.md).

## Current milestone: branch `workspaces` (persistent sandbox workspaces and panel)

Contract and decisions (operator-approved): see "Persistent sandbox workspaces" in
[architecture.md](architecture.md). Acceptance: a live local agent is created,
budgeted, granted grouped access, builds and tests a project, its files are reviewed
and previewed in the panel, and a later conversation after a restart resumes in the
same workspace; unauthorized access is refused; benchmark compared with the baseline.

Done: publication of changed files, offline toolchains (64 processes, no swap),
read-only workspace views and sandboxed preview, changed files in evidence, the
workspace panel with live run progress (commits through `ee868ac`). Native suite
487 passed; real isolation and browser suites pass (31/31).

Baseline benchmark on `main` (x3, `qwen3:4b`): 34/42, 1,204 s, 308k/139k tokens, $0
(`.local/benchmark/workspace-baseline-x3.json`).

Verification: [workspaces-verification.md](workspaces-verification.md). The token-estimate
correction (approved) is in; the live acceptance passed 3 of 3 predetermined attempts;
benchmark 31/42 against 33/42 on `main` back to back, investigated (one model slip in a
different task); the worktree failure is an environment artifact (WSL clone passes).

## Exact next actions, in order

1. Operator review of PR #5 and the remaining limitations in the verification record;
   merge on approval (still draft).
2. Then the next roadmap item (delegation and scheduling not started).

Environment notes: the normal app on port 8000 runs from `main`
(`scripts\start-windows.cmd`). The real database has no scoped grants, so the
stale `execution_run`/`file_create` grants after this branch affect no real agent. The real
database is at schema 9; its pre-migration backup is in `.local/benchmark/backup/`.
WSL Chromium needs `libnspr4` before WSL browser tests can run.
