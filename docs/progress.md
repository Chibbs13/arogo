# Development progress

`main` includes PR #7. Updated 2026-12-23.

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

- PR #5: persistent sandbox workspaces and the workspace panel (publication of
  changed files, offline toolchains, read-only views, sandboxed preview, live
  progress, the approved token-estimate correction). Live acceptance 3/3
  predetermined attempts, but three later runs failed on model behavior, one on the
  same code; benchmark 31/42 against 33/42 on `main`. See
  [workspaces-verification.md](workspaces-verification.md).

- PR #7 (`cd5b4ef`): agent-creation schema and argument-error fixes; `qwen3.5:9b-q4_K_M`
  is the default, with reasoning on for that model only. Live demonstration 5/5,
  benchmark 42/42. See [local-model-evaluation.md](local-model-evaluation.md).

## Current milestone: provider integration (branch `providers`)

Audit, official limitations, contract and acceptance: [provider-plan.md](provider-plan.md).
**Plan awaiting operator approval; nothing implemented.**

## Roadmap order (operator decision, 2026-12-23)

1. **Provider integration and authentication**: local, subscriptions through the official
   Codex and Claude Code programs, and cloud APIs; chosen per agent in the UI. Direct
   ChatGPT sign-in is deferred.
2. Live cross-provider validation.
3. Adaptive learning, once provider integration is stable. Decisions are recorded in
   [learning-plan.md](learning-plan.md).
4. Multi-agent delegation and swarms. Design reference: the task-management mockup. Reuse
   the engine, identities, workspaces, permissions, verification and receipts; no second
   orchestration engine.

## Exact next actions, in order

The provider plan is approved (2026-12-23), with at most 150 live requests per subscription.
Milestone 1 (Claude adapter, branch `providers`) and the milestone 2 code (Codex adapter,
branch `providers-codex`) are implemented; offline tests pass on Windows and Linux. The
safety check passed with the real Claude Code 2.1.357 (Windows) and Codex 0.179.0 (Windows)
and 0.177.4 (Linux). **Neither provider has answered a live request yet.**

1. Operator signs in to Claude in Arogo's separate profile.
2. Run `scripts/live_subscription.py --provider claude --model haiku --attempts 5
   --max-requests 150 --ledger .local/live-claude.txt`; record results; open the PR.
3. Live-test Codex after its allowance resets (2026-12-26).
4. Milestone 3: the UI.

Environment notes: the normal app on port 8000 runs from `main`
(`scripts\start-windows.cmd`). The real database has no scoped grants, so the
stale `execution_run`/`file_create` grants after this branch affect no real agent. The real
database is at schema 9; its pre-migration backup is in `.local/benchmark/backup/`.
WSL Chromium needs `libnspr4` before WSL browser tests can run.
