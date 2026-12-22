# Development progress

`main` is `8e055b7`. Development resumed 2026-12-22.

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

## Ready for merge: branch `permissions` (PR open, awaiting approval)

The four approved permission simplifications: registration is the host grant
(`operator_grants` removed), grants approve authority rather than description prose
(equivalent stored grants carried forward at startup), isolation verifies itself at
startup and fails closed, and workspace access is granted as one proposal with
distinct Read, Write and Execute levels. Native 462 / WSL 463 / real isolation 26 /
browser 30/30 / smoke; see [permissions-verification.md](permissions-verification.md).

## Exact next actions, in order

1. Merge the `permissions` PR on operator approval.
2. Persistent sandbox workspaces (approved). Define the contract first: where the
   per-agent workspace lives, size limits, lifecycle and how it maps to the existing
   workspace resource and grants.
3. The approved UI concepts: not recorded in the repository; get them from the
   operator.
4. Token overestimate (measured 3.5–5.9 bytes per token, estimate assumes 1 plus
   1,024 + 128 per message): test whether the installed Ollama can report an exact
   prompt token count. No new calibration machinery.
5. Then the software-engineering agent milestone.

Environment notes: the normal app on port 8000 runs from `main`
(`scripts\start-windows.cmd`). Starting `permissions` with real data rewrites
equivalent grants to the new digest, which `main` would then treat as stale; the
real database currently has no scoped grants. The real
database is at schema 9; its pre-migration backup is in `.local/benchmark/backup/`.
WSL Chromium needs `libnspr4` before WSL browser tests can run.
