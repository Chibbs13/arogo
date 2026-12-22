# Development progress

`main` is `ef1c229` (Phase 4C). Phase 5A is on the pushed branch `phase5a`.

## Direction (accepted 2026-12-21)

Hybrid architecture: persistent agents and one engine loop, controlled privileged
host tools, and sandboxed general execution. Order of work:

1. Close Phase 5A and merge (operator approval required).
2. Context compaction instead of the hard `context_limit` stop.
3. Execution limits that allow real multistep work.
4. Risk-tiered approvals; grant digests that ignore description prose.
5. Capability benchmark as the release gate.
6. Persistent per-agent sandbox workspace.
7. Delegation, then scheduling, then skill evolution.

Billing, model routing and token calibration are frozen: maintained, not extended.
Paid inference stays at $0. Major architectural changes and merges need approval.

## Current milestone: close Phase 5A

Done: acceptance defects fixed (`b779e64`); full live run **10/11** with local
`qwen3:4b`; gates rerun (see `phase5a-verification.md`, Phase 5A.4).

Open:

- **Decision:** `create_and_edit` fails because the model never calls `file_verify`;
  `file_create`/`file_edit` already re-read and verify their own writes and say so.
  Either keep the check and accept a known model-instruction failure, or remove the
  redundant tool and the step (a criterion change, so it needs operator approval).
- Push `phase5a`, confirm CI, then merge on approval.
- WSL Chromium needs `libnspr4` (system package) before WSL browser tests can run.
