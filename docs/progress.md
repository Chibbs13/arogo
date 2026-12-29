# Development progress

`main` includes PR #29. Updated 2026-12-29.

## Direction (accepted 2026-12-21)

Hybrid architecture: persistent agents and one engine loop, controlled privileged
host tools, and sandboxed general execution. Billing, model routing and token
calibration are frozen. Paid inference stays at $0. Merges and major architectural
changes need operator approval.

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

## Agent discovery (PR #22, merged 2026-12-28, `22b074e`)

The third and last fix, audit finding 7. `read_catalog` finds any agent by ID or name, pages past 20 and
reports exact counts. No schema change. A final review of all eight findings on `22b074e` found no regressions;
the defects it left were fixed in milestone 1.

## Authoritative roadmap (operator decision, 2026-12-28)

This replaces every earlier order. Do not expand or reorder it without the operator's approval.

1. **Known defect cleanup and the adaptive learning keyword fix.** Complete, 2026-12-28.
2. **Portable installation, automatic backups and onboarding.**
3. **Internal technical pilot.**
4. **Sequential and coordinated parallel delegation.**
5. **Persistent teams and swarms with bounded approval.**
6. **Full UI overhaul**, from the original mockups and the conversation-first design philosophy.
7. **Desktop application packaging.**
8. **Product beta.**

Decided with it:

- The full UI overhaul must happen before the product beta, which represents the intended product
  experience. It follows teams.
- Scheduling is deferred.
- The control center is a separate future consideration, not part of the overhaul. Keep the main interface simple.
- A Windows PC that can run the local 9B model is acceptable for initial technical testing.
- Still deferred from before: direct ChatGPT sign-in.
- Added 2026-12-29: before any external distribution, sequential delegation and the UI overhaul are finished, and
  real ChatGPT onboarding and installation on a clean machine are tested.
- **Arogo is local-first, not local-only** (clarifies milestone 2, not a new milestone). It must launch with no
  inference provider. Onboarding offers local (Ollama), subscription (official programs, within their
  distribution limits) or cloud (the user's own key and an approved spending limit), changeable later. Ollama and
  model downloads are optional: offered only after choosing local, with the size shown and explicit consent.
  Never switch providers silently or start paid inference. Reuse the provider code; billing, routing and
  calibration stay frozen. Significant architectural changes for this need approval first.

Milestones 4 and 5 each need an approved contract before code, and reuse the engine, identities,
workspaces, permissions, verification and receipts; no second orchestration engine. Both contracts should consider
the receiving agents' execution limits (see the pilot findings below). The mockups stay outside
this repository; the operator has them.

## Current: milestone 2, portable installation, automatic backups and onboarding

Plan approved 2026-12-28, as three pull requests, each reviewed before the next starts:

1. **Automatic backups** (PR #25, merged 2026-12-29, `68c7b16`; the real database was identical after the
   restart). Verified copies before every upgrade and once a day, and `--restore`. No schema change. Design: "Backups" in [architecture.md](architecture.md).
2. **Portable installation and starting without a provider** (PR #26, merged 2026-12-29, `8e986e8`; the real database was
   identical after the restart, and the final zip passed the local-model and database-copy checks). One zip with
   Python and the interface built in, shared privately with the pilot tester. CI installs and uses it with no
   Ollama, model or provider. Design: "Starting without a provider" in [architecture.md](architecture.md).
3. **Onboarding** (PR #27, merged 2026-12-29, `4e2a927`; the real database was identical after the restart; design: "Onboarding" in [architecture.md](architecture.md)): provider choice and setup inside Arogo; API keys only in Windows Credential Manager, failing
   safely without it, never in SQLite, backups, logs, browser storage or files; new agents may use a provider the
   user set up, but send nothing before the user approves it and keep $0 spending; guided WSL setup with
   automatic detection and no administrator rights for Arogo itself; and one confirmation for a folder that keeps both permission checks and records.

## Internal pilot findings

**1. The first live handoff failed with the wrong reason** (2026-12-29; fixed by PR #28, `fdc174d`, deployed the same day; the real database was identical after the restart).
Senior Software Engineer, on ChatGPT, was asked for a written plan of about 1,500 words with a limit of 2,048 output
tokens. Codex was still sending text when Arogo stopped it, and the card said "Codex reported no usage" and
"Model requests: 0".

- Cause: Codex has no output limit, so Arogo stops a reply by size, at 8 bytes per allowed token. Codex reports usage
  only after a reply, and the missing usage was checked before the cutoff. The old test had them in the other order.
- Evidence: the run lasted 67 of 120 seconds; Codex's own log ends in the middle of the reply text, with no error or
  completion; the same order reproduces the message offline. The size received was not recorded, so the cutoff is
  a strong inference, not a measurement. The failed run is kept unchanged.
- Fix: the cutoff is reported as such, with the setting to raise. The request counts as attempted with unknown usage. A
  finished reply over its limit now also states its measured tokens. Limits and budgets are unchanged, and nothing is retried.
- Not included: recovering the partial reply.
- **Backlog:** a failed request to a local model is not counted. Only subscription and paid requests are recorded before
  they are sent, so a local request that fails or times out shows as "Model requests: 0". Successful ones are counted correctly.

**For milestones 4 and 5:** Arogo planned that task without seeing the receiver's limits; its catalogue does not list them.
Planning and delegating should consider the receiving agent's execution limits (output tokens per call, total tokens,
time, steps and tool calls), so a task is sized to fit, split, or shown to the operator with the limit it is likely to reach.

## Automatic resource limits (approved 2026-12-29, before milestone 4)

Agents should use what their model can do, within approved spending, without the operator setting numbers.

1. **Streaming and stalls** (branch `streaming-stalls`, in review): only silence ends a request, and local requests
   queue. Fixes the hidden 120-second limit on every local and paid reply, which reported a busy Ollama as not
   running. Design: "Slow or stalled replies" in [architecture.md](architecture.md).
   Real checks without any account: Claude Code and Codex pass the offline safety check with the new settings;
   `qwen3.5:9b` finished a 38-second reply and a tool call with a 3-second client timeout, and two agents took turns.
   Not verified live: Claude, ChatGPT and paid API replies.
2. **Automatic limits:** output sized by model, context and approved money; better input estimates; loop protection.
3. **Approval rule, Advanced settings and a one-time offer to switch existing agents.**

Limits, budgets and approvals are unchanged by PR 1. There is no database change.

## Milestone 1: complete (PR #23, merged 2026-12-28, `192f421`)

Each fix had a test that failed first, all 18 live lesson cases passed on the local model, and CI on `main` is
green. After the restart the real database was identical to its backup.

- A reply that changed files without the operator's check always says so. Running some other program no
  longer hides it. `executed_after_change` is gone.
- Rejected skills no longer push others off Arogo's list, which can now be searched and paged like agents.
- A lesson's keywords must tell its work apart. Results: [learning-verification.md](learning-verification.md).
- Paging tests fail instead of looping forever if paging breaks.
- Outdated statements in the README, `.env.example` and this file are corrected. Claude subscriptions are
  described as personal use only, as [provider-plan.md](provider-plan.md) requires.

No schema change. Not part of it, and blocking nothing: each agent has one check in one workspace, which the
milestone 4 contract must address; a pass is not withdrawn if files change after the reply; open tasks are
not paged; changed tests are recognised by file name; agent search misses names in another Unicode form.

## Exact next actions, in order

1. The operator reviews automatic resource limits, PR 1 (streaming and stalls). Deploying it needs separate
   approval. PR 2 follows after review.
2. The sequential delegation contract needs the operator's approval before it is written, including whether one approval covers a whole sequence.
3. Not verified yet: a real API request with a saved key, and a PC that never had Arogo's tools.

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
database is at schema 13. Backups: `.local/backup/before-pr28-schema-13/` (current), `.local/backup/before-pr27-schema-13/`, `.local/backup/before-pr26-schema-13/`, `.local/backup/before-pr23-schema-13/`,
`.local/backup/before-pr22-schema-13/`, `.local/backup/before-lifecycle-schema-12/`,
`.local/backup/after-pr19-schema-12/`, `.local/backup/before-handoffs-schema-11/`,
`.local/backup/after-pr17-merge/` and `.local/backup/before-learning-schema-10/`. Develop branches in a separate Git worktree: the running
app serves its interface from this checkout, and restarting it from a branch would migrate the real
database.
WSL Chromium needs `libnspr4` before WSL browser tests can run.
