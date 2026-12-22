# Development progress

Phase 5A; Phase 5B is out of scope. `main` remains `ef1c229`.

## Current milestone: Phase 5A.3 — live task acceptance

Entry: clean `phase5a` at `ee6cce9`; its
[CI](https://github.com/Chibbs13/arogo/actions/runs/50934743718) passed. Phase 5A.2
is closed, committed and pushed.

Contract: reuse `scripts/benchmark_tools.py` and the regular application factory,
authenticated API, engine and gateway. Only installed local Ollama inference and
disposable test data; $0 cumulative/run budgets. No production tools/dependencies
or new execution paths. Synthetic fixture identities start unprivileged; exact
capabilities are approved through the existing operator API.

Acceptance priorities: find/read documents, create/edit/verify files, isolated
Python computation, diagnose/repair/test a defect, and recover from a missing file.
Preserve prior live memory/MCP/denial/specialist evidence rather than rerun it.
Independent file/test-result checks must reject unsupported model claims. Persist
full receipts, operator decisions, usage/call counts and timing after each task.

Focused benchmark/API/auth checks: **27 passed natively (2.74 s)** and **27 passed
in WSL (2.82 s)**. Regressions reject model-only claims, failed execution output,
modified tests and lost task checkpoints. Production engine/tools are unchanged.
The original fourteen requirements and nine live objectives are mapped in the
verification report. Earlier direct-engine memory/MCP/denial/specialist results
are preserved with their actual path/limits.

First live native console evidence: document reading passed; create/edit reached
correct content but failed verification criteria. The pasted command split before
the report option, so receipts were lost and the other three tasks never started.
Console JSON rows are preserved as operator-transcript evidence. A failing parser
regression now prevents running the CLI without a report. No production fix or
task-specific prompt change was made.

Attempt 02 saved its failure correctly: setup used GET for the POST-only execution
probe and received 405, before any inference/tool dispatch. A real API regression
reproduced the method mismatch; the harness now uses POST and records HTTP method,
path/status and structured errors. Production code/prompts/limits are unchanged.

Attempt 03 is complete and inspected: **2/4 strict checks passed**. Real isolated
Python output `338350` and missing-file recovery passed. Create/edit wrote and
verified the correct file state, but the model omitted requested `file_verify`.
Repair submitted LF text for CRLF input; exact-match refusal left the source
unchanged and tests never ran. Guards/prompts/fixtures were not weakened to pass.
All 11 calls used local Qwen, with 8 receipts, 33,044 input / 18,194 output tokens,
163.109 summed task seconds and $0 spent/held/budget. Including the first console
attempt: 17 model calls, 12 receipts, 52,530 / 27,841 tokens, 250.906 task seconds.
Full receipts, exact approvals and independent snapshots remain under ignored
`.local/phase5a/`. The first document-reading success has console-only provenance.

Final checks: native focused **28 passed (2.09 s)**; ordinary WSL backend suite
**400 passed, 10 skipped (13.40 s)**; Ruff/format/diff passed. A new regression
preserves correct CRLF/LF conflict rejection without writes. No production code,
new dependencies, tool catalog entries or architecture were changed.

Exact next action: checkpoint the verified harness/tests/evidence docs on `phase5a`
and verify remote CI if Git permits. Phase 5A.3 acceptance remains **partial**, with
two strict checks failing; do not declare it or full Phase 5A passed. Stop this
milestone here and do not repeat unchanged inference, merge main or begin Phase 5B.

Publication blocker: staging the seven source/documentation paths failed creating
`.git/index.lock` (Permission denied). Nothing is staged; no new commit, push or CI
is claimed. Include untracked `tests/test_benchmark_tools.py` in the checkpoint.
An ignored source-only archive under `.local/phase5a/checkpoints/` preserves this
work alongside the ignored reports; it is not a substitute for a Git commit.

## Previous checkpoints

`2568dee` established the workflow; `f0f3b4f` preserved/hardened the tools;
`ee6cce9` closed Phase 5A.2. All are pushed to `phase5a`. Native Windows verified
**73 passed, 1 file-symlink skip**; direct WSL **74 passed**, including real
isolation/cancellation/fresh-process recovery. The three native filesystem errors
were sandbox restrictions, not reproduced normally. Full historical evidence is
in `phase5a-verification.md`. Source-patch backups are ignored, not Git checkpoints.

## Remaining release gates

Phase 5A.2 acceptance is closed. Full Phase 5A live Ollama acceptance, final full
regressions/browser checks and complete phase diff review remain open. Phase 5A is
not release-ready. Checkpoint all valid source
(including untracked files) on `phase5a`; do not merge or publish main before gates
pass. No paid inference or new dependencies are authorized by this milestone.
