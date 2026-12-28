# Development progress

`main` includes PR #21 (`657fd2d`). Updated 2026-12-28.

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

- PR #6 (`432d784`): the recorded `qwen3.5:9b` local model evaluation, documentation only.

- PR #7 (`cd5b4ef`): agent-creation schema and argument-error fixes; `qwen3.5:9b-q4_K_M`
  is the default, with reasoning on for that model only. Live demonstration 5/5,
  benchmark 42/42. See [local-model-evaluation.md](local-model-evaluation.md).

- PR #8 (`8995eb6`): Claude and ChatGPT subscriptions through the official programs, backend routes
  only; the UI came with PR #9.

- PR #9 (`2da3392`): provider configuration UI: Providers panel and one provider, model and
  consent control per agent.

- PR #8 to #15: providers validated live (Ollama, Claude, Codex, mixed setups) and accepted by the
  operator on 2026-12-26. See [providers-verification.md](providers-verification.md).

- PR #16 (`e3efca2`) and PR #17 (`639884b`): adaptive learning, and the fix that keeps a learned
  skill's description out of later context. Contract: [learning-plan.md](learning-plan.md).
  Checks, live results and limits: [learning-verification.md](learning-verification.md).

## Latest milestone: approved handoffs (PR #18, merged 2026-12-27)

Contract: [handoff-plan.md](handoff-plan.md), approved 2026-12-27. Arogo proposes one task for one
existing agent, the operator approves it, and the result returns with evidence. Checks, live results
and limits: [handoff-verification.md](handoff-verification.md). A hardening pass then flagged checks an
agent changed itself, and kept memory notes and other agents' skills from crossing between providers.

## One verification verdict (PR #20, merged 2026-12-28, `e9babeb`)

The first of three fixes from an external audit that was validated on 2026-12-28. The backend decides once whether
a check verifies the work; the card, chat, learning and skill results use that answer. Results: "One verdict"
in [handoff-verification.md](handoff-verification.md). The real database was backed up to
`.local/backup/after-pr19-schema-12/` and is unchanged; no schema change was needed.

## Task lifecycle and speed (PR #21, merged 2026-12-28, `657fd2d`)

The second fix. Open handoffs stay listed, failed and stopped tasks move to Past tasks, a review without a
live revision leaves the result open, declined cards keep their settings, and listing uses a few connections
at any size. Results: "Finding, returning and recording tasks" in
[handoff-verification.md](handoff-verification.md). The operator approved migration 013. The real database went
from schema 12 to 13 on 2026-12-28: all 25 tables identical to the backup, integrity and foreign keys clean.

## In review: agent discovery (PR C, branch `agent-discovery`)

The third and last fix, audit finding 7. `read_catalog` finds any agent by ID or name, pages past 20 and
reports exact counts. Its inputs, permissions and the rest of its result are unchanged. No schema change.

## Roadmap order (operator decision, 2026-12-23)

1. **Provider integration and authentication**: local, subscriptions through the official
   Codex and Claude Code programs, and cloud APIs; chosen per agent in the UI. Direct
   ChatGPT sign-in is deferred.
2. Live cross-provider validation.
3. Adaptive learning, once provider integration is stable. Decisions are recorded in
   [learning-plan.md](learning-plan.md).
4. Multi-agent delegation and swarms. The first step, approved handoffs, is merged; chains,
   parallel work and teams each need their own contract. Design reference: the task-management mockup,
   which is not in this repository; the operator supplies it for the UI overhaul. Reuse
   the engine, identities, workspaces, permissions, verification and receipts; no second
   orchestration engine.

## Exact next actions, in order

1. The operator approves Claude for Arogo again under About; its profile gained the handoff tool.
2. Before external beta: the focused keyword check in
   [learning-verification.md](learning-verification.md), once approved.
3. The operator reviews PR C, then chooses the next phase. Sequential handoffs and the UI overhaul have not
   started.
4. Follow-up, not started: for an agent without a check, "Changed files were not run or tested" disappears as
   soon as any program runs afterwards, even one in another workspace. `executed_after_change` in
   `runs.evidence` does not compare workspaces.
5. Senior Software Engineer in the real database often times out: its 10-second limit is shorter than its
   model's load time. The operator can raise it to 120 seconds in that agent's settings.

The operator accepted the gaps listed in [providers-verification.md](providers-verification.md)
on 2026-12-23. PR #11:
updating the launcher while Arogo runs can no longer start it twice, and a second start is refused
before it opens a database.

Power loss on 2026-12-26, after PR #17 was pushed: no source, Git or database damage found. The real
database passed integrity and foreign-key checks and matches its pre-migration backup apart from
migration 011. All suites were rerun on PR #17: Windows 646 passed, 15 skipped; Linux 643 passed,
18 skipped; browser 37 passed; Ruff, TypeScript and ESLint clean.

Environment notes: the normal app on port 8000 runs from `main`
(`scripts\start-windows.cmd`). The real database has no scoped grants, so the
stale `execution_run`/`file_create` grants after this branch affect no real agent. The real
database is at schema 13. Backups: `.local/backup/before-lifecycle-schema-12/` (current),
`.local/backup/after-pr19-schema-12/`, `.local/backup/before-handoffs-schema-11/`,
`.local/backup/after-pr17-merge/` and `.local/backup/before-learning-schema-10/`. Develop branches in a separate Git worktree: the running
app serves its interface from this checkout, and restarting it from a branch would migrate the real
database.
WSL Chromium needs `libnspr4` before WSL browser tests can run.
