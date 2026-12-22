# Development progress

`main` is `416548e`. Development resumed 2026-12-22.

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

## Ready for merge: branch `verification` (PR open, awaiting approval)

Completion evidence from receipts beside every answer, and an optional operator-set
verification command per agent that the engine runs after file changes (details in
[architecture.md](architecture.md)). Final review fixed three issues (`8e038e8`).
Backend 425 native / 426 WSL, browser 29/29, smoke; full benchmark 34/42 with
`verified_repair` 3/3 vs `multi_file_repair` 0/3 in one session.

## Exact next actions, in order

1. Merge the `verification` PR on operator approval.
2. Permission simplification (next roadmap item).
3. Persistent sandbox workspaces.
4. Token overestimate (measured 3.5–5.9 bytes per token, estimate assumes 1 plus
   1,024 + 128 per message): test whether the installed Ollama can report an exact
   prompt token count. No new calibration machinery.
5. Then the software-engineering agent milestone.

Environment notes: the normal app on port 8000 runs from `main`
(`scripts\start-windows.cmd`); do not run it from `verification` with real data,
because a saved verification check would not load on `main`. The real
database is at schema 9; its pre-migration backup is in `.local/benchmark/backup/`.
WSL Chromium needs `libnspr4` before WSL browser tests can run.
