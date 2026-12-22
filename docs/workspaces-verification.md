# Persistent workspaces: verification (2026-12-22)

Branch `workspaces`. All inference local (`qwen3:4b`), $0, disposable data. Evidence
files are under `.local/` (ignored).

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
