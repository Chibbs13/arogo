# Capability benchmark

`scripts/benchmark_tools.py` runs 14 tasks (the eleven original Phase 5A acceptance
tasks, plus `long_conversation`, `multi_file_repair` and `verified_repair`) through the
normal application, authenticated API, engine and tool gateway, using an installed
local Ollama model and disposable data. Checks are independent of model claims
(files on disk, tool receipts, isolated execution output). Paid inference is never
contacted. Live runs are opt-in; routine tests exercise the harness offline.

```
python scripts/benchmark_tools.py --model qwen3:4b --repeat 10 --report <new-file>.json
```

`--repeat N` runs the whole benchmark N times, each on fresh state and a fresh
application process, and checkpoints one report with per-task and overall pass
rates, mean/total tokens, model and tool calls, time, and a failure category per
failed task (error code, else the failed checks). The report records the commit and
whether the tree was clean.

## Baseline: merged architecture, `qwen3:4b` (2026-12-22)

This first baseline had the original eleven tasks.

Commit `67a843a` (clean; engine identical to `main` `55b5d09`), native Windows,
RTX 4070 SUPER, Ollama `qwen3:4b` fully on GPU, 10 runs, $0. Report:
`.local/benchmark/baseline-qwen3-4b-x10.json` (not committed).

| Task | Passed | Mean in / out tokens | Mean tools | Mean s | Failures |
| --- | ---: | ---: | ---: | ---: | --- |
| find_and_read | 1/10 | 3,094 / 2,170 | 1.1 | 16.9 | 9 skipped the requested `file_read` (answered from the search excerpt) |
| create_and_edit | 0/10 | 6,204 / 7,044 | 1.0 | 66.3 | 9 empty final answer (`provider_protocol`), 1 `execution_timeout` |
| python_computation | 10/10 | 3,589 / 2,866 | 1.0 | 25.2 | — |
| repair_and_test | 10/10 | 17,817 / 5,836 | 3.0 | 50.4 | — |
| store_knowledge | 10/10 | 1,643 / 793 | 1.0 | 6.7 | — |
| retrieve_after_store_reopen | 10/10 | 1,967 / 756 | 1.0 | 5.7 | — |
| approved_mcp | 10/10 | 1,541 / 1,227 | 1.0 | 9.9 | — |
| recover_missing_file | 10/10 | 8,722 / 2,677 | 3.0 | 20.9 | — |
| reject_unauthorized_path | 10/10 | 368 / 646 | 1.0 | 4.8 | — |
| dynamic_specialist | 9/10 | 14,873 / 4,805 | 2.1 | 42.7 | 1 `proposal_conflict`: a second, different `create_agent` for `mica`; its receipt says `uncertain` although the store rolled back (receipt-accuracy defect, open) |
| specialist_independent_use | 9/9 | 1,259 / 713 | 1.0 | 5.6 | — (not run when the specialist failed) |

Overall: **89/109 task attempts (81.7%)**, 0/10 runs with every task passing;
258 model calls, 161 tool calls, 609,517 input / 294,608 output tokens, 42.4 min.

## Context compaction (`82b03f4`)

New task `long_conversation`: 40 earlier exchanges (~160 KB, more than the agent's
context) with a code word in the newest; the agent must answer it. Same session:

| | long_conversation | Full runs (3×), other tasks |
| --- | --- | --- |
| Before | 0/3 (`context_limit`, no model call) | — |
| After | 3/3, 3,677 input tokens, ~5 s | 28/35: find/read 0/3, create/edit 0/3 (`output_limit`); seven tasks 3/3 plus long_conversation 3/3; dynamic_specialist 2/3 (a proposal omitted a tool and was correctly refused), so specialist use ran 2/2 |

Tasks without earlier history send identical requests, so compaction cannot affect them.

## Execution budgets (`9dae521`)

The harness now uses the limits the master grants (before: 6 steps, 4 tool calls,
120 s; after: 20, 20, 600 s). New task `multi_file_repair`: two defects in
`shapes.py`, three tests, checked by an isolated `unittest` run.

| | multi_file_repair | Full runs (3×), other 12 tasks |
| --- | --- | --- |
| Before | 0/3: both defects fixed; claimed "All tests passed" without running them | — |
| After | 0/3, same behaviour | find/read 0/3, create/edit 0/3 (`output_limit`); ten tasks 3/3 |

Full run after: **30/39** task attempts (76.9%) = ten tasks at 3/3: the nine passing
before compaction (dynamic_specialist now 3/3) plus long_conversation. The 9 failures
are find/read, create/edit and the new multi_file_repair, 3 each. Across all 204
recorded attempts no task stopped at `tool_limit` or `step_limit`.

**Main open capability problem: unverified completion claims.** `qwen3:4b` repeatedly
reports success for steps it did not perform (tests, reads). The independent checks
catch this, but a software-engineering agent must not do it.

## Completion evidence and verification (`2ca5100`)

New task `verified_repair`: the same two-defect fixture under other names; the operator
sets the agent's verification command through the settings API; the check also
requires the engine's verification to pass on the final files. Same session, 3 runs:

| Task | Passed | Notes |
| --- | --- | --- |
| multi_file_repair (unchanged, model-driven) | 2/3 | The failure answered "Tests pass" with no execution; evidence shows "not run or tested". 0/3 in two earlier sessions. |
| verified_repair | 3/3 | Verification passed on the first check each time; answers described the changes without invented test results. |

Full three-run benchmark on the final code (`8e038e8`, clean tree, $0):
**34/42 task attempts** = eleven tasks at 3/3 (the ten passing before plus
`verified_repair`) and find/read 1/3. Failures: find/read 2 (skipped the requested
read), create/edit 3 (empty final answer, `provider_protocol`), `multi_file_repair` 3
(claimed success without running tests). In the same session `verified_repair` passed
3/3 against `multi_file_repair` 0/3 on the same fixture: the operator-set check is
the difference.

## Reading these numbers

- Sampling is temperature 0, as in production. Within one Ollama runner state a
  prompt follows the same trajectory: 8 of 10 `create_and_edit` runs were token-for-
  token identical (5,687 then 1,508 output tokens, then an empty answer). Repeats are
  therefore not independent samples; they measure stability, and 0/10 or 10/10 mostly
  reflects one trajectory.
- Runner state changes outcomes. Before this baseline the identical `create_and_edit`
  prompt passed 5/5 isolated repeats with a different first response; three isolated
  and three read-then-edit repeats afterwards failed 0/6. Order of tasks was not the
  cause. Compare models or changes only within one session, back to back.
- Most output is thinking: `create_and_edit` spends ~5,700 tokens (~45 s) before its
  first tool call. Failures cluster where thinking is long.
- Second model size: not measured. Only `qwen3:4b` is installed and the operator chose
  not to download another.
