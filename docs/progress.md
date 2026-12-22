# Development progress

`main` is `416548e`. Development is **paused at the operator's request** (2026-12-22).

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

## Unmerged: branch `verification` (pushed, no PR)

Completion evidence from receipts beside every answer, and an optional operator-set
verification command per agent that the engine runs after file changes (details in
[architecture.md](architecture.md)). Backend 422 native / 423 WSL, browser 29/29;
live `verified_repair` 3/3. A full three-run benchmark on it was stopped by the host
for low memory before any run completed.

## Exact next actions, in order

1. With enough free memory (close other GPU and memory-heavy apps), on branch
   `verification`: `python scripts/benchmark_tools.py --model qwen3:4b --repeat 3
   --report .local/benchmark/verification-full-x3.json` (native Python, with
   `PYTHONPATH=scripts`). Record results in `benchmark.md`.
2. Open the `verification` PR with that evidence; merge only on operator approval.
3. Token overestimate (measured 3.5–5.9 bytes per token, estimate assumes 1 plus
   1,024 + 128 per message): test whether the installed Ollama can report an exact
   prompt token count before a request. Keep the 1-token-per-byte bound unless an
   exact count replaces it; no new calibration machinery.
4. Then the software-engineering agent milestone.

Environment notes: the normal app on port 8000 is not running; start it with
`scripts\start-windows.cmd`. Ollama keeps running, with no model loaded. The real
database is at schema 9; its pre-migration backup is in `.local/benchmark/backup/`.
WSL Chromium needs `libnspr4` before WSL browser tests can run.
