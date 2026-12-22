# Persistent workspaces: verification (2026-12-22)

Branch `workspaces`. All inference local (`qwen3:4b`), $0, disposable data. Evidence
files are under `.local/` (ignored).

## Summary after the token-estimate correction

The live acceptance passed in all three predetermined attempts (steps 1–9, including a
restart and a resumed conversation). The benchmark branch result is 31/42 against
33/42 on `main` back to back; the gap is one model error landing in a different task
(below). The worktree-only test failure is an environment artifact.

Automated checks at `3687be5`: native 494 passed, 14 skipped; WSL clone 496 passed, 12
skipped; WSL with real isolation 507 passed, 1 skipped; browser 31/31; Ruff, TypeScript,
ESLint and the build clean.

### Token-estimate correction (operator-approved)

Regression first: a 32K window and a ~6,500-token reasoning step left the next step
5,803 of its 8,192 output tokens (`test_a_long_reasoning_step_leaves_the_next_step_its_output_budget`);
now 8,192. Further tests: only the base call's own output is credited; nothing when a
later model call followed it in its run (escalation); host-attached verification calls
and provider state counted in bytes; the byte bound stays the ceiling; tool results stay
in bytes. Real data, 103 calls on the branch benchmark: no actual input above its
estimate; calibrated estimates fell from a median 3.0× actual (`main`) to 1.35× (lowest
1.09×). Only the local Ollama adapter calibrates, so paid reservations are unaffected.

### Live acceptance, three predetermined attempts (`6eca717`+)

An earlier attempt was stopped by the host for low memory during its build (not an
acceptance result; voided, its disposable data removed). Then, one after another:

| Attempt | Result | Create | Build | Resume | Calls | Tokens in / out | Cost |
|---|---|---|---|---|---|---|---|
| 1 | PASS | 54 s | 67 s | 157 s | 15 | 129,292 / 26,395 | $0 |
| 2 | PASS | 55 s | 71 s | 151 s | 15 | 129,135 / 26,794 | $0 |
| 3 | PASS | 54 s | 67 s | 154 s | 15 | 128,719 / 26,170 | $0 |

Each: Arogo proposed Forge; approved; one workspace with grouped Read/Write/Execute;
budgets and `python3 -m pytest -q` verification set in settings; live steps shown;
`tally.py`, `test_tally.py` and `index.html` created, pytest run by the agent, verification
passed; files, test output and the page reviewed in the panel; forged token, parent path
and unknown workspace refused; Arogo restarted; new conversation; Forge read both files,
added `top()` and its tests, kept the old ones; 4 tests passed and verification passed.
In each resume one `file_edit` was denied for a missing `workspace` and corrected by the
model. At temperature 0 the attempts follow nearly the same trajectory: they show the
flow is reproducible, not three independent samples. Evidence:
`.local/workspaces/live/fixed-{1,2,3}/` (screenshots, generated files, results). This
flow does not exist on `main` (no panel or publication), so it was not run there.

### Benchmark, back to back on one machine (x3, `qwen3:4b`)

| | `main` `5375c88` | branch `6eca717` |
|---|---|---|
| Task passes | 33/42 | 31/42 |
| Model / tool calls | 102 / 63 | 103 / 64 |
| Input / output tokens | 306,755 / 139,190 | 323,390 / 150,351 |
| Duration | 1,187 s | 1,319 s |
| Paid calls | 0 | 0 |

Per task, only two differ: `verified_repair` 3/3 on `main` and 0/3 on the branch (in
both full runs of each), and `find_and_read` 0/3 against 1/3 (same behavior in all six
trajectories: the answer is taken from search contents without the required read; the
tools are unchanged). Investigation of `verified_repair`: each report has exactly three
`file_edit` calls denied for a missing `workspace` out of 12. On `main` they fall in
`multi_file_repair`, which fails on both sides anyway; on the branch in
`verified_repair`, whose retry then fixed one of two defects, which verification
correctly rejected. Tasks use separate agents with fresh contexts. Run alone, the task
passed 3/3 on the branch. So the gap is the same model slip landing in a different task;
which task it lands in is consistent across the two full runs. Mitigating the slip itself
(for example a default workspace) would change tool schemas and grants and is not done
here. The branch also uses about 5% more input tokens and 11% more time, mostly from
the extra steps these trajectories take.

### Worktree test failure

`test_repeated_runs_use_fresh_state_and_checkpoint_a_summary` failed only in WSL from
the Windows-created worktree: its `.git` file holds `C:/...`, which WSL git cannot
resolve, so `rev-parse` returned nothing. Relative worktree links need Git 2.48; Windows
Git here is 2.47 and would refuse the repository extension, so it was not changed. From a
WSL-native clone of the branch: 496 passed, 12 skipped; with real isolation, 507 passed,
1 skipped.

## Earlier record (before the correction)

## Automated checks

| Check | Result |
|---|---|
| Native backend suite | 490 passed, 14 skipped |
| WSL backend suite | 491 passed, 12 skipped, 1 failed: `test_repeated_runs_use_fresh_state_and_checkpoint_a_summary` (WSL git cannot read a worktree made from Windows, so `commit` is None; passes natively and on `main` in WSL) |
| Real OS isolation (WSL, `AROGO_TEST_ISOLATION=1`), execution and permission tests | 73 passed |
| Ruff check and format; TypeScript; ESLint; production build | clean |
| Browser suite (Windows, real backend, deterministic provider) | 31/31 |

Covered by regression tests, among others: every changed file published after a
successful run and nothing after failure, limits or cancellation; forged exports
(traversal, `.ssh`, caches, invalid base64, oversize, too many files) rejected; links
skipped and deletions reported, not applied; a workspace edit during a run blocks
every write; a conflict after a partial publication is recorded as uncertain (a
defect found in review, fixed with a failing test first); persistence across
separate real runs with `node --test` and pytest; another agent's workspace refused
(`resource_denied`, denied receipt, nothing written); views require the operator;
preview tokens end on re-approval and new sessions; the browser test checks from
inside the preview frame that the parent page, storage and the API are unreachable.

## Live acceptance (`frontend/tests/workspace.live.spec.ts`)

Four attempts, none passed end to end. Reported as they happened:

1. **Steps 1–8 passed; step 9 failed.** Arogo proposed Forge (ollama, `qwen3:4b`,
   $0, no tools or skills); approved. Workspace approved; Read, Write and Execute
   granted as one proposal. Budgets and `python3 -m pytest -q` verification set in
   settings. Live progress showed real steps. Forge created `tally.py`,
   `test_tally.py` and `index.html` in 77 s, ran pytest itself (a first attempt with
   the wrong kind failed, then 3 passed), and verification passed and was current.
   Files, Terminal and Preview showed the real files; the generated page rendered in
   the sandboxed frame. A forged preview token (404), a parent path (400) and an
   unknown workspace (403) were refused; Arogo had no panel. After an application
   restart the files were still listed. In a new conversation the resume request
   failed: `provider_protocol` (the model returned an invalid final response).
2. **Build failed: `output_limit`** after creation succeeded.
3. Same, with the per-call output budget raised to 16,384 in settings.
4. Same; the failing run was captured. Second model call: 8,434 measured input
   tokens, 32,054 estimated, 714 output tokens. The engine bounds output by the
   model window (32,768) minus the conservative input estimate, which here was 3.8×
   the measured input, leaving 714 tokens. This is the known token overestimate
   (progress, next action 4) in the frozen token-calibration area; it is not changed
   here.

Screenshots from attempt 1: `.local/workspaces/live/01-progress.png` to
`04-preview.png`; results `attempt1-result.json` to `attempt4-result.json`.

Not verified live: resuming in a later conversation (step 9) end to end. It is
covered by the real-isolation persistence test and by attempt 1 up to the request.

## Capability benchmark (x3, `qwen3:4b`, temperature 0)

| | `main` `5375c88` | branch `ee868ac` |
|---|---|---|
| Task passes | 34/42 | 30/42 |
| Model calls / tool calls | 103 / 67 | 102 / 63 |
| Input / output tokens | 308,461 / 139,142 | 322,960 / 152,126 |
| Duration | 1,204 s | 1,332 s |
| Paid calls | 0 | 0 |

Differences: `verified_repair` 3/3 → 0/3, `find_and_read` 1/3 → 0/3;
`create_and_edit` 0/3 on both (`provider_protocol` on `main`, `output_limit` on the
branch). At temperature 0 the three repeats follow nearly the same trajectory, so a
task moves by three. Run alone, `verified_repair` passed 3/3 with the branch's tool
wording and 1/3 with `main`'s, so the full-suite result reflects context-sensitive
trajectories rather than a consistent effect of the wording. The headline result is
still lower on the branch and is reported as measured.
