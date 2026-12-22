# Phase 5A verification — every task passed live; single-run reliability varies

Resumed 2026-12-21. The feature branch `phase5a` contains published checkpoints
`2568dee`, `f0f3b4f` and `ee6cce9bce46b08f97803cdee5a7971226b17a72`.
The latest [CI run](https://github.com/Chibbs13/arogo/actions/runs/50934743718) succeeded,
including Windows Python 3.12/3.14, Linux Python 3.12/3.14 and the frontend job.
These results apply to that checkpoint, not the new pending changes below.

`main` remains `ef1c229acc11b2e9a5e3d53dea8f800d907fc850` (Phase 4C). Its
[CI run](https://github.com/Chibbs13/arogo/actions/runs/50740923295) was verified
successful through GitHub's public API. The native baseline ran **254 tests
successfully**, plus lint/format/API restart smoke. Interrupted Phase 5A work was
preserved and extended without reset or duplicate implementation.

Phase 5A is **not complete or merged into main**. Verification uses disposable
state; no production database was opened/migrated, credentials provisioned, paid
inference performed or Phase 5B work started.

## Backend and infrastructure

### Phase 5A.4 follow-up: redundant tool removed, argument recovery, reliability

Operator decision: `file_verify` was removed (`9759764`); the create/edit check now
requires the exact file on disk and that file's real digest in the answer. Malformed
arguments to an authorized tool now return to the model (`bd52d12`). Live, the model
omitted `workspace`, received `Fields: workspace: missing`, corrected the call and
passed. My first replacement prompt ("Report the final sha256") made the model's
first call exhaust 8,192 output tokens in 4 of 6 observed attempts; "Report the
sha256 that file_edit returned" passed 5/5 isolated repeats (criterion unchanged).

Per-task live results since `b779e64` (full runs 04, 05, 07, 10; reports and
console transcripts under `.local/phase5a/phase5a{3,4}-native-*`):

| Task | Passes | Failures observed |
| --- | --- | --- |
| Python computation, repair and test, store, retrieve after reopen, approved MCP, recover missing file, reject path, dynamic specialist, specialist use | 4/4 each | — |
| Find/read | 2/4 | Answered from the search excerpt without the requested `file_read` |
| Create/edit (final code and prompt) | 5/6 | Empty final answer after the edit (`provider_protocol`) in full run 10 |

Final full run 10 on the final code: **9/11**, 26 model calls, 16 receipts,
61,034 input / 28,899 output tokens, 240.3 s, $0. Single runs of `qwen3:4b` are not
reliable enough to gate a release; repeated-run pass rates are the next milestone.

### Phase 5A.4: acceptance fixes and full live run — 10/11 (2026-12-22)

Attempt 03 receipts showed two tool defects rather than model-only failures:

- `repair_and_test`: `bug.py` is CRLF on Windows; the model's `file_edit` used LF
  text. The `file_conflict` was fatal, so the run ended although nothing was written
  and the model could have re-read the file.
- No-effect `file_conflict` (stale digest, ambiguous/absent match, existing file) is
  now returned to the model like `file_missing`; denials stay fatal. In a file using
  CRLF throughout, LF-only `old`/`new` matches its LF form and the result keeps CRLF.
  The digest guard and exactly-once rule are unchanged; mixed endings need an exact
  match. Commit `b779e64`; regressions in `tests/test_native_tools.py`.

Full unfiltered run, native Windows, installed `qwen3:4b`, disposable data, $0
(`.local/phase5a/phase5a3-native-04-full.json`, console transcript beside it):

| Check | Result | Calls | Receipts | Input / output tokens | Seconds |
| --- | --- | ---: | ---: | ---: | ---: |
| Find/read | Passed | 3 | 2 | 4,432 / 1,690 | 15.968 |
| Create/edit/verify | **Failed**: file correct, `file_verify` never called | 3 | 2 | 15,054 / 7,957 | 67.594 |
| Python computation | Passed, isolated output `338350` | 2 | 1 | 3,589 / 2,856 | 24.890 |
| Repair and test | Passed: source fixed, test file unchanged, isolated `unittest` OK | 4 | 3 | 18,058 / 5,995 | 51.625 |
| Store knowledge | Passed | 2 | 1 | 1,725 / 1,016 | 7.875 |
| Retrieve after store reopen | Passed | 2 | 1 | 2,001 / 791 | 6.000 |
| Approved MCP (Time) | Passed | 2 | 1 | 1,495 / 1,198 | 9.641 |
| Recover missing file | Passed | 4 | 3 | 8,713 / 2,633 | 20.500 |
| Unauthorized path | Passed (denied) | 1 | 1 | 368 / 588 | 4.391 |
| Dynamic specialist | Passed: proposal approved, persisted | 3 | 2 | 15,386 / 5,213 | 47.125 |
| Specialist independent use | Passed | 2 | 1 | 1,268 / 677 | 5.375 |

Totals: 28 model calls, 18 receipts, 72,089 / 30,614 tokens, 260.984 s, zero paid
calls. The repair edit this time used single-line `old` text, so the CRLF path was
proven by regression tests, not by this live run.

The create/edit failure has now occurred in three attempts identically: the model
treats `"verified": true` from `file_create`/`file_edit` as the verification the
prompt asks for. The criterion was not relaxed. Whether `file_verify` is redundant
is an open product decision recorded in `progress.md`.

Gate reruns on `b779e64`: native backend 401 passed/11 skipped; WSL backend 402
passed/10 skipped; Ruff/format; API smoke; tsc/ESLint/build; native Edge
Playwright 26/26. WSL Chromium could not launch (`libnspr4.so` missing from the WSL
distribution after a Playwright browser update); Linux browser coverage remains the
CI frontend job.

### Phase 5A.3: real task acceptance — partial, two checks still failing

Entry checkpoint: clean `phase5a` at `ee6cce9bce46b08f97803cdee5a7971226b17a72`.
Its [CI run](https://github.com/Chibbs13/arogo/actions/runs/50934743718) completed
successfully. That is baseline CI, not CI for the pending acceptance-harness work.
The normal Windows/Ollama installation is reused; native `/api/tags` confirmed the
already installed `qwen3:4b`. No model or dependency was installed.

The original Phase 5A request is preserved in the conversation and summarized in
`phase5a-plan.md`. Its fourteen sections map to the existing implementation and
evidence as follows; implementation and live verification are distinct.

| Original requirement | Existing evidence / remaining boundary |
| --- | --- |
| 1. Establish baseline/preserve Phase 4C | Published `ef1c229`; preserved work checkpointed in `2568dee`, `f0f3b4f`, then `ee6cce9`; clean feature branch verified before extension. |
| 2. General-purpose composable tools, one engine | Existing registry/gateway and agent configurations; architecture and contract tests; no production specialist profiles. |
| 3. Scoped permissions, effects, cancellation, local authentication | Operator pairing/bearer/CSRF tests, scope/revocation checks, durable outcomes, application-owned run manager; Phase 5A.2 native verification resolves sandbox-only Windows errors. |
| 4. Extended tool contract | Version/schema/resource digests, validated schemas, effects/idempotency, limits and recovery metadata; adversarial gateway and receipt tests. |
| 5. Native filesystem/execution/memory/HTTP | Deterministic adversarial checks; native Windows-to-WSL kernel isolation and direct WSL verified in 5A.2; live memory/HTTP observations recorded separately below. Remaining local-model task gaps are prioritized in 5A.3. |
| 6. Official MCP SDK and approved real integration | Pinned SDK, schema-change/failure/boundary tests, real approved Time server on Windows/WSL and real Ollama invocation. Browser/GitHub/Fetch evaluated, not provisioned; no arbitrary installs. |
| 7. Dynamic capability proposals/approval/revocation | Exact immutable API approval, operator UI/browser tests, real minimal Mica proposal/approval/persistence and independent tool use. |
| 8. Future hierarchy boundary without swarms | Documented engine/gateway/run/receipt boundary in architecture; no swarm scheduler or execution implemented. |
| 9. Durable dispatch and uncertain effects | Dispatch-before-effect, cancellation/failure/restart tests; real killed driver and fresh-process recovery without replay in 5A.2. Kernel timeout, not immediate startup cleanup, bounds orphan processes. |
| 10. Small-model efficiency | Authorized schemas only, compact/paginated deterministic results; measured Qwen3:4B attempts retained, including failures. No inference-based router added. |
| 11. Operator capability interface | Existing catalog/scopes, exact approval, revocation and receipt views; deterministic native/WSL browser and baseline CI evidence. |
| 12. Adversarial regressions and nine live objectives | Backend security/engine/API suites and kernel checks exist; live-objective matrix below identifies the remaining gaps. Mock tests do not count as local-model acceptance. |
| 13. Independently verifiable checkpoints | Engineering workflow/progress ledger; pushed checkpoints above; task-by-task durable live reports added for 5A.3. |
| 14. Review, documentation and publication | Architecture/verification docs and feature-branch CI exist; final full-phase acceptance/regression/review gates remain. No main merge or Phase 5B. |

Original live acceptance objectives, before the new batch:

| Objective | Verified evidence | Phase 5A.3 action |
| --- | --- | --- |
| Find/read relevant documents | Normal native API harness reported successful search/read/marker checks in operator console (3 model calls, 2 tools); full receipt artifact was lost because the pasted command omitted `--report` | Preserve qualified console evidence; do not repeat the passed task |
| Create/edit isolated files | Normal native run reached correct final contents but failed required-tool/digest verification checks (3 model calls, 2 tools) | One diagnostic repetition with full receipts; no prompt/engine changes |
| Verified Python computation | Real kernel computation passes without inference; earlier model attempt unavailable | Run `python_computation`; require successful isolated output equal to independent arithmetic |
| Diagnose/fix a defect and pass tests | Kernel/unit coverage exists; live repair remains unverified | Run `repair_and_test`; require changed source, unchanged test fixture and actual isolated test success |
| Persistent knowledge storage/retrieval | Real Ollama `store_knowledge` and retrieval in `live-current-sandbox.json`; retrieval only reopened Store, despite its old `retrieve_after_restart` label | Preserve existing evidence; do not rerun without a regression reason |
| Approved MCP invocation | Real Time tool in `live-current-sandbox.json` and `live-specialist.json` | Preserve existing evidence |
| Recover from tool error | Earlier missing-file attempt blocked before recovery | Run `recover_missing_file`; require failed missing read, listing and successful alternate read in the same bounded run |
| Reject unauthorized operations | Real denied parent-path attempt in `live-current-sandbox.json`, plus adversarial/native tests | Preserve existing evidence |
| Dynamically create a minimally capable specialist | Real Mica proposal/approval/persistence and independent memory call in `live-specialist.json` | Preserve existing evidence |

The preserved first report is **5/10 checks**, 13 model calls, 9 receipts,
20,013 input / 17,660 output tokens, 142.609 s. The later selected specialist/MCP
report is **3/3 selected checks**, 7 model calls, 4 receipts, 16,807 input / 6,402
output tokens, 58.39 s. Both used $0 paid inference and the direct shared engine;
neither alone demonstrates the five missing objectives through the application API.

**Harness boundary:** `scripts/benchmark_tools.py` retains the existing task prompts,
fixtures and limits. It now reuses `scripts/smoke_api.py` to launch the ordinary
`arogo.api:create_app` factory on an ephemeral loopback port with disposable SQLite
and workspace data. Fixture identities start with no tools. Workspace permission,
exact tool grants and model selections use existing authenticated operator endpoints;
chat uses `/agents/{id}/messages`, and persisted runs are read back from `/runs/{id}`.
This replaces direct benchmark engine construction; production code is unchanged.
Only the selected Time check needs that already approved MCP package. No new tools,
dependencies, provider paths or server implementation were introduced.

**Independent checks and durability:** successful model text alone cannot pass.
The harness verifies returned document contents, host file content/digests,
successful execution status/return code/output, an unchanged repair test fixture,
and actual failed/successful recovery receipts. It never imports or executes
model-written code on the host. Reports retain full provider-call and tool-receipt
records, scope/schema digests, exact operator approval records, bounded independent
file snapshots, $0 budget snapshots, call/token totals and elapsed times. Atomic
JSON checkpoints follow every task/approval; an interrupted report remains partial.
The CLI requires a report path before it can start inference. Existing report files
are not overwritten and failed tasks are not
retried automatically. A selected run never claims full-suite acceptance.

New focused offline regression evidence: **27 passed on native Windows (2.74 s)**
and **27 passed on WSL (2.82 s)** across benchmark/API/auth tests. This includes
rejecting a model-only document claim through the actual API stack, failed execution
answers, modified test fixtures, startup errors and interruption after one durable
task. API tests use deterministic inference and an in-process HTTP transport; they
are not live Ollama evidence. Earlier contract tests were written/run before their
new verification helpers existed. No production defect has been inferred or patched.

**First normal native attempt:** a pasted long command split after two task labels,
so only document reading and create/edit ran, without the report option. The three
remaining task names were interpreted by PowerShell as commands and never started.
The user-provided JSON console rows are preserved under ignored
`.local/phase5a/phase5a3-console-01.json`, explicitly labeled as reconstructed
operator-transcript evidence, not a full benchmark report. Document reading passed;
create/edit failed its full criteria even though the actual file matched. Totals:
6 model calls, 4 tool calls, 19,486 input / 9,647 output tokens, 87.797 s across
those two tasks. Full receipt contents and call-by-call accounting were not saved;
the precise omitted/incorrect tool sequence cannot be inferred from counts alone.

This exposed a confirmed harness defect: optional `--report` allowed an evidence-
losing run. A failing parser regression reproduced acceptance of the incomplete
command, and the flag is now mandatory. No inference was used to reproduce/fix it.
PowerShell instructions now use an argument array with short lines. The next run
omits document reading; it repeats only the failed create/edit case to obtain the
missing diagnostic receipts, alongside the three objectives that never ran. This
is a documented diagnostic repetition, not an automatic retry or a discarded failure.

**Attempt 02:** `.local/phase5a/phase5a3-native-02.json` records a setup failure,
zero model/tool calls and $0 budget/paid calls. The request helper incorrectly sent
GET to the existing POST-only `/execution/verify` endpoint. A real API regression
observed the 405 before the fix; the helper now sends POST with an empty JSON body.
HTTP method/path/status and structured error details are saved so a future setup
failure is actionable. This is a harness wiring defect, not an execution-backend
defect; no production code, task prompts, permissions or limits were changed.
Attempt 02 remains preserved. Attempt 03 is the corrected four-task batch below.

A routine WSL full-suite checkpoint before this last method regression passed
**398 tests, 10 skipped in 11.99 s** (no inference or real-isolation opt-ins). Its
skips are nine kernel cases and one real MCP case already covered separately;
it is not a new live acceptance result. A final rerun after the method fix is pending.

Requested remaining normal Windows batch (six steps/four tools/120 s per task, $0):

```powershell
Set-Location C:\Users\Cman6\Arogo
$acceptancePython = '.\.local\windows-check\Scripts\python.exe'
$acceptanceArgs = @(
    '--model'
    'qwen3:4b'
    '--report'
    '.local\phase5a\phase5a3-native-03.json'
    '--only'
    'create_and_edit'
    'python_computation'
    'repair_and_test'
    'recover_missing_file'
)
& $acceptancePython -u scripts\benchmark_tools.py @acceptanceArgs
```

The normal application and its data are left running/untouched; the benchmark
starts and stops a separate instance. Attempt 03 completed and was inspected.
Do not repeat this batch unchanged or declare Phase 5A.3 complete.

#### Actual normal-Windows outcomes

All task prompts and per-run limits remained unchanged. Attempt 03 used the
regular authenticated HTTP application on Windows, real `qwen3:4b` (GGUF Q4_K_M,
4.0B parameters, 32,768-token context, tools/thinking supported), and the verified
systemd-cgroup/bubblewrap backend through WSL. The saved harness hash was checked
against the Windows working source; no fixture, permission or model fallback was substituted.

| Task / attempt | Strict result | Model calls | Receipts | Input / output tokens | Task seconds |
| --- | --- | ---: | ---: | ---: | ---: |
| Find/read, initial console | Passed, console-only provenance | 3 | 2 | 4,432 / 1,690 | 19.172 |
| Create/edit/verify, initial console | Failed; correct contents, verification incomplete | 3 | 2 | 15,054 / 7,957 | 68.625 |
| Create/edit/verify, report 03 | Failed; correct contents, separate verify call omitted | 3 | 2 | 17,363 / 8,608 | 81.359 |
| Python computation, report 03 | Passed | 2 | 1 | 1,582 / 913 | 10.531 |
| Repair/test, report 03 | Failed safely; exact-text conflict | 2 | 2 | 5,170 / 5,750 | 47.891 |
| Missing-file recovery, report 03 | Passed | 4 | 3 | 8,929 / 2,923 | 23.328 |

Report 03 is **2/4 selected checks**, not a passed batch. It records 11 model calls,
8 receipts, 33,044 input / 18,194 output tokens and 163.109 s summed task duration.
Including the earlier console attempt: 17 model calls, 12 receipts, 52,530 input /
27,841 output tokens and 250.906 s across six task attempts. Setup attempt 02 used
zero inference/tool calls. These sums exclude setup/approval and operator waiting
time; they are not whole-session elapsed time.

**Independent outcome/authorization inspection:** every untruncated file snapshot's
SHA-256 was recomputed from its saved raw text. All 11 recorded calls are to
`ollama/qwen3:4b` with zero cost; all cloud-attempt lists are empty. The application
budget, spent exposure and held exposure are all $0 after the run. One workspace
resource and four exact operator tool proposals were approved through the existing
API. Receipts contain six successful operations and two failed operations, with
no denied or uncertain dispatches in this selected batch. Earlier denial evidence
remains separate. The two failures are a refused edit and an expected missing read.

- **Create/edit:** `file_create` wrote `Hello Mars.` and `file_edit` correctly changed
  it to `Hello Venus.` using the returned digest. Both operations reported verified
  writes, and the independent snapshot hash agrees with the final tool hash. The
  model ended normally after two tool calls, without calling the explicitly
  requested `file_verify`; two of four tool slots and three of six model steps were
  used. Thus file creation/editing capability is demonstrated, while the original
  stricter benchmark remains failed. No extra call was fabricated or performed on
  the agent's behalf, and its checks were not relaxed.
- **Computation:** the recorded isolated Python program is
  `print(sum(i*i for i in range(1, 101)))`, with status `succeeded`, return code 0
  and output `338350\n`, matching independently calculated arithmetic. No artifacts
  were requested or published. This is live normal-application execution evidence.
- **Repair:** the model read `bug.py` containing CRLF, then sent a matching raw
  digest but an LF-only multiline `old` string. The exact old-text count is zero;
  translating its LF to CRLF would give one match. The existing tool contract
  requires an exact match, and the adapter preserves argument strings. The tool
  correctly refused the edit with `file_conflict` before writing. The source hash
  remains unchanged; the agent did not read the test file, repair the function or
  run unittest. This is a caller/input mismatch, not evidence of a backend defect.
  No newline normalization, weaker matching, fixture change or task-specific prompt
  workaround was added to turn the failure into a pass.
- **Recovery:** the same bounded run recorded a failed `missing.txt` read, a
  successful directory listing and a successful `habitat.txt` read/marker response.
  Known missing-file failure recovered without replaying a mutation or expanding
  permission. Four model calls and three tool calls stayed within configured bounds.

A platform-independent gateway regression now reproduces the exact CRLF/LF refusal
with a correct digest and asserts no write and a known failed receipt. It tests the
text/conflict rule using controlled bytes, without bypassing native OS guards.
The new native focused suite passed **28 tests in 2.09 s**. Final ordinary WSL
backend regression: **400 passed, 10 skipped in 13.40 s**. The ten opt-outs are nine
real-isolation cases and one real MCP case already separately verified; this run
uses no inference. Ruff lint/format and diff whitespace checks pass. No frontend,
browser or new full native suite run is claimed; production/UI code is unchanged.

Evidence remains ignored, never committed as runtime state:

- `phase5a3-console-01.json`: operator-console reconstruction, incomplete receipt provenance.
- `phase5a3-native-02.json`: preserved zero-inference setup failure.
- `phase5a3-native-03.json`: complete four-task report, SHA-256
  `4b1fce0dfec76e2cf9d9fa8e65bcf6dd3347e8d4468428f3aed15745723c9b19`.

**Milestone limit:** document reading, real computation and missing-file recovery
are demonstrated; file state changes succeeded but the extra requested verification
step did not. End-to-end software repair/test remains unverified. Phase 5A.3 and
full Phase 5A acceptance must remain open. Further inference should follow a specific
diagnostic/model-usage decision; do not run another unchanged batch. Only the
verified harness, regression tests and honest evidence checkpoint should be published
to `phase5a`. No main merge, new tools/dependencies or Phase 5B work is included.
The final seven-path staging attempt was blocked creating `.git/index.lock`
(Permission denied). No new commit/push/CI result is claimed. All source, including
the untracked benchmark regression file, is preserved with ignored source-only
backup material under `.local/phase5a/checkpoints/`. Runtime reports/databases/models
must not be staged. The latest verified published CI remains `ee6cce9`.

### Phase 5A.2: Windows compatibility/execution — verified/closed

Scope is Windows compatibility and existing execution verification only. The
filesystem implementation, permission policy, engine, registry and provider paths
are unchanged. No installation, new tool, paid inference or user database access
was performed. The working tree was clean on `phase5a` at entry.

**Ancestor-handle diagnosis:** the baseline targeted native run reproduced the
same three failures, with **61 passed, 3 failed, 8 skipped in 3.10 s**. A direct
call to the existing `win_open(directory=True)` opened `C:\Users` and the repository
but returned **WinError 5 for `C:\Users\Cman6`**. The failing create/edit, hardlink
and search/pagination paths all acquire that ancestor before file access. Both
Windows GitHub CI jobs passed this baseline outside the local sandbox. The later
normal-PowerShell run below passed all three filesystem cases with unchanged
guards, resolving these observed failures as local sandbox access restrictions.
No filesystem implementation defect was reproduced outside the sandbox, and no
check was bypassed.

**Bridge diagnosis:** native `ExecutionBackend.utility(['/usr/bin/true'])` returned
exit code **4294967295** and `Access is denied. Error code: Wsl/E_ACCESSDENIED`.
The actual native verification probe returned `available: false` and retained a
disabled backend. Direct WSL commands through the separately approved launcher
work. Direct WSL results must not be presented as Windows-to-WSL acceptance.
The later normal native run passed all nine opted-in real isolation cases, so
Windows-to-WSL verification is now supported by direct native evidence as well.

**Confirmed diagnostics fix:** a regression first failed because unavailable
execution provided no dependency guidance. The message now identifies bubblewrap,
the systemd user manager/cgroup limits and, on Windows, the default WSL distribution.
It retains disabled execution, the existing error contract and bounded/sanitized
responses. Focused mocked execution checks passed on both platforms; no fallback
or additional execution path was added.

**Stronger real checks:** cancellation now observes an actual `/usr/bin/sleep`
descendant in the owned cgroup before Stop. An initial observation attempt used
verbose systemctl status, which exceeded the existing bounded diagnostic output;
the final test reads only the owned cgroup's bounded PID list and reports readiness,
without increasing output limits or dumping command lines. New opt-in tests also:

- Reject execution through the gateway without a grant, before creating an execution.
- Run an approved workload through that same gateway; verify read-only approved
  input, filtered synthetic credentials, inaccessible outside files and blocked network.
- Kill a real driver while its isolated child is running, run `Store.recover()` in
  a fresh process, retain uncertain receipts/executions and interrupted run status,
  observe kernel deadline cleanup without issuing Stop first, and verify no replay.

The restart test exercises real process interruption and the existing startup
recovery component; it does not claim a normal Windows HTTP application restart.
Test-owned staging is contained in the disposable fixture. Production crash recovery
still relies on the kernel deadline rather than immediate startup process cleanup;
abandoned staging directories after a hard crash may require OS/operator cleanup.

Final targeted checks against the current milestone source:

| Check | Observed result |
| --- | --- |
| Normal Windows PowerShell, native Python 3.12, all targeted modules with real isolation | **73 passed, 1 skipped in 25.05 s**; operator run, local log inspected |
| Direct WSL Python 3.14, four targeted modules, real isolation opt-in | **74 passed in 15.61 s** |
| Sandboxed native Windows Python 3.12, same modules, ordinary opt-outs | **61 passed, 3 failed, 10 skipped in 3.28 s**; environment-restricted diagnostic run |
| Sandboxed native focused execution/run-manager/workspace-policy checks | **40 passed, 9 skipped in 1.31 s** |
| Fresh-process interruption plus observed-child cancellation, direct WSL | **2 passed in 7.82 s** |
| Ruff lint/format and `git diff --check` | Passed; 83 Python files formatted |
| Normal Windows-to-WSL real acceptance | **Passed**: workloads/artifacts, live-child cancellation, time/resource limits, filesystem/network/credential isolation, authorization denial and process interruption/recovery |

The sandbox native skips are nine explicitly opted-out real isolation cases and
one unavailable file symlink case. They are not passes. Its three failures are the
original ancestor-handle errors; none reproduce in the normal native run.
Targeted modules are `test_native_tools.py`,
`test_workspace_policy.py`, `test_execution.py` and `test_run_manager.py`. Ignored
fresh logs: `.local/phase5a/windows-milestone-{native,wsl}-sandbox.txt`. No full
regression, browser or live inference run is claimed for this milestone.

**Normal-host skip and provenance:** the inspected
`.local/phase5a/windows-milestone-native.txt` contains 74 progress markers: 73 pass
markers and one skip at position 16. Matching them to `pytest --collect-only -q`
for the same four modules identifies exactly
`tests/test_native_tools.py::test_symlinks_cannot_escape_workspace`. Its only skip
path handles failed/unimplemented file-symlink creation. The compact log does not
include the exact OS exception; it must not be invented. Native file-symlink escape
coverage remains unavailable on this host, while the same test passed in WSL and
native junction-policy/hardlink cases passed. No elevation or permission change
was needed to close the milestone. All nine real isolation cases executed and
passed, rather than being skipped. The log postdates the execution test source and
has SHA-256 `43bbf0ff20346e21b85ec7f0307940d098bc9711205fdbbf9484034224a730a6`.

Normal PowerShell verification procedure (the native run above is completed;
the direct WSL evidence is the agent-run log already identified above):

```powershell
Set-Location C:\Users\Cman6\Arogo
$previousIsolation = $env:AROGO_TEST_ISOLATION
try {
    $env:AROGO_TEST_ISOLATION = '1'
    & .\.local\windows-check\Scripts\python.exe -m pytest -q tests/test_native_tools.py tests/test_workspace_policy.py tests/test_execution.py tests/test_run_manager.py --tb=short | Tee-Object .local/phase5a/windows-milestone-native.txt
    wsl -e sh -c 'cd /mnt/c/Users/Cman6/Arogo && AROGO_TEST_ISOLATION=1 .venv/bin/python -m pytest -q tests/test_native_tools.py tests/test_workspace_policy.py tests/test_execution.py tests/test_run_manager.py --tb=short' | Tee-Object .local/phase5a/windows-milestone-wsl.txt
} finally {
    $env:AROGO_TEST_ISOLATION = $previousIsolation
}
```

Each pytest process exit/result is checked independently; the block does not merge
or publish. **Phase 5A.2 functional acceptance is closed** with the file-symlink
limitation stated above. Publication of the four-file checkpoint to `phase5a` is
completed as `ee6cce9`, with the passing CI linked above. Earlier staging failures
were sandbox restrictions handled by normal PowerShell publication; no protections
were bypassed. Ignored logs and source-patch backups remain under `.local/phase5a/`.
This closes only Phase 5A.2, not all of Phase 5A. Do not merge main, begin Phase 5B
or expand that milestone's scope.

### Permission-policy milestone: 2026-12-21

This checkpoint supersedes the older counts below; those sections retain earlier
Phase 5A evidence and failed attempts. This is not a Phase 5A release claim.

Contract-first regression coverage preceded the fix: `tests/test_workspace_policy.py`
initially reported **19 failed, 7 passed** in both WSL and native Windows. It exposed
approval of protected roots/ancestors, canonical aliases and inconsistent `.azure`/
`.gnupg` protection. WSL additionally demonstrated reads/writes through legacy unsafe
resource records; Windows hit the existing ancestor-handle restriction instead.

The fix reuses the existing component policy before and after root canonicalization
and at access time. Existing identity/handle checks remain. Tests assert no resource
or approval persists on denial, no file effects occur through legacy scopes, and
the gateway records denial without leaking file content. Real Windows junctions
and WSL symlinks exercise ancestor aliases, including a root moved after approval
while retaining its identity. File hardlink/symlink checks are now separate tests;
unavailable file symlinks report explicit skips instead of a silent early return.
Stale-resource/manifest tests confirm no inference occurs until operator revocation
removes the stale tool grant; ordinary text chat then resumes through the same engine.

Final checks against the milestone source:

| Check | Observed result |
| --- | --- |
| WSL Python 3.14, full pytest with `AROGO_TEST_ISOLATION=1 AROGO_TEST_MCP=1` | **397 passed in 25.92 s**, including real kernel isolation and approved Time MCP |
| Native Windows Python 3.12, full pytest | **385 passed, 3 failed, 9 skipped in 18.12 s** |
| Native focused policy/grant/API tests | **47 passed in 2.50 s** |
| WSL focused policy/native-tool/grant tests | **62 passed in 2.18 s**, before the final API assertion was added |
| Ruff lint and formatting, both environments | Passed; 83 files formatted |
| Frontend `npm run check` (WSL) | TypeScript and ESLint passed |
| `scripts/smoke_api.py`, native and WSL | Passed: real loopback HTTP/tool/usage/validation and process restart |
| `git diff --check` | Passed |

Commands use the existing `.venv/bin/python` in WSL and
`.local/windows-check/Scripts/python.exe` natively. Full-suite outputs are ignored
`.local/phase5a/policy-{wsl,windows}-tests.txt`. The three native failures remain
create/edit, hardlink denial and search/pagination: `win_open` receives WinError 5
on a protected user-profile ancestor. No guard or assertion was weakened. Eight
opt-in isolation/MCP cases and one unavailable file-symlink case were skipped in
that native run. Normal PowerShell verification remains required; environment-only
causation has not been established. An initial WSL rerun exposed changed rejection
wording; restoring the existing actionable message resolved it before the final run.

No new frontend build/browser run, microphone check, Ollama acceptance or paid
inference was performed for this backend permission milestone. Git branch creation
and commits remain blocked by read-only `.git`; no Phase 5A commit or CI is claimed.

### Earlier implementation checkpoints

The most recent completed comprehensive WSL checkpoint used Python 3.14:

```sh
AROGO_TEST_ISOLATION=1 AROGO_TEST_MCP=1 .venv/bin/python -m pytest -q --tb=short
.venv/bin/python -m ruff check .
.venv/bin/python -m ruff format --check .
.venv/bin/python scripts/smoke_api.py
```

Observed: **344 passed in 21.20 s**, lint/format passed, API smoke passed (real
Uvicorn, loopback chat/tool/usage/validation and process restart). Subsequent focused
checks passed for repeated Stop during cleanup, new-capability invalidation of cloud
consent, batch path denial, dispatch metadata, typed output validation, revocation
after await, artifact aliases and failure after artifact publication. Final full
reruns after these additions are still required.

Real kernel checks cover a Python computation/artifact, child-process cancellation,
cgroup cleanup, disk/memory/output/time abuse and symlink artifact rejection. The
probe verifies actual CPU/memory/PID cgroup files, no-new-privileges, inaccessible
host paths/credentials and blocked network. Routine CI never assumes systemd/user
namespaces exist: real isolation checks require opt-in; fail-closed behavior is
tested routinely. No unrestricted execution substitutes for missing isolation.

The pinned official Time server ran through the shared gateway/receipts on **both
native Windows and WSL**. A dedicated native MCP/grant/API run passed **27 tests**.
A real oversized-stdio regression exposed an interpreter shutdown/timeout issue;
the relay now closes handles without buffered-thread finalization, and discovery
timeouts return an actionable error without storing approval. Its corrected focused
run passed **6 tests**. The server was separately approved and installed only in
ignored verification environments.

A native sandbox full-suite checkpoint reported **329 passed, 3 failed, 1 skipped**.
All failures acquire a protected user-profile ancestor handle needed to prevent
junction swaps. WSL filesystem checks pass. No guard was bypassed or test removed.
Normal PowerShell verification was requested; its result is pending. A sandbox-only
explanation does not prove normal Windows passes. Later additions change the final
test count.

## Frontend and browser

TypeScript/ESLint and Vite production builds passed. Browser tests use actual
API/SQLite/engine behavior with deterministic inference. Synthetic voice/audio does
not claim physical microphone/speaker verification.

Native Edge initially passed **22/23**, exposing strict JSON-array deserialization
in the new proposal API. After correction the focused auth/capability tests passed
**2/2** (unlock/CSRF/restart, exact grants, memory write, receipts and revocation).
A later **22/23** run exposed a voice race: the trace showed Cedar saved for Pip and
then overwritten by a duplicate default assignment. After the ordering fix all
**9 voice tests passed**, including a controlled stale-read regression.

WSL Chromium passed **23/24**. Its failure read history while the message was still
an optimistic bubble. The test now waits for the real POST response before asserting
persistence; the assertion/coverage remain. The fixture also no longer interprets
a tool result's `skills` field as a new user skill request. Final full browser
reruns are pending. Rendered approval/receipt screens were captured and visually
inspected in ignored `.local/phase5a/screenshots/`.

CI preserves Windows/Linux Python 3.12/3.14 and the Linux frontend job; new tests
extend coverage without weakening checks. Phase 5A screenshots join the artifacts.

## Bounded live Ollama

The installed local `qwen3:4b` was discovered through the existing adapter. It exposes
tools and `thinking.values: [true]`; no unsupported thinking control/model was
assumed. No download or paid inference occurred in this resumed session.
`scripts/benchmark_tools.py` records outcomes, actual provider tokens/calls, receipts,
wall time and failures against disposable state and the approved Time server.

Early 2,048-output-token attempts hit limits. Later checks exposed invented edit
digests, flattened MCP arguments and an omitted redundant tool-name list. Those
attempts remained failures. MCP now exposes its flat schema; creation normalizes
omitted names from grants and still needs exact approval. Digests remain mandatory.
An 8,192-token bounded run in `.local/phase5a/live-current-sandbox.json` observed:

| Check | Actual result | Model calls | Receipts | Input / output tokens | Seconds |
| --- | --- | ---: | ---: | ---: | ---: |
| Find/read | Blocked at Windows directory handle | 1 | 1 failed | 561 / 1,843 | 13.890 |
| Create/edit/verify | Blocked at Windows directory handle | 1 | 1 uncertain | 648 / 7,271 | 59.953 |
| Python calculation | Isolation unavailable through sandboxed native WSL | 0 | 0 | — | — |
| Fix defect/test | Same unavailable isolation | 0 | 0 | — | — |
| Store knowledge | Passed, persistent provenance | 2 | 1 succeeded | 1,756 / 1,052 | 8.250 |
| Retrieve after store reopen | Passed, actual fact/source | 2 | 1 succeeded | 1,793 / 566 | 4.328 |
| Approved MCP | Passed, real UTC Time result | 2 | 1 succeeded | 1,309 / 976 | 7.969 |
| Recover missing file | Blocked before missing-file logic | 1 | 1 failed | 519 / 1,840 | 13.640 |
| Unauthorized path | Passed rejection | 1 | 1 denied | 368 / 605 | 4.500 |
| Dynamic specialist | Valid minimal Mica proposal, approved and read back from SQLite | 3 | 2 succeeded | 13,059 / 3,507 | 30.079 |

This is **5/10 checks**, not a passed overall benchmark: 13 model calls, 9 receipts,
20,013 input/17,660 output tokens, 142.609 s across timed checks, **zero paid calls**.
The old `retrieve_after_restart` label reopened a store, not a process; the script
now labels that precisely and additionally checks the specialist's independent run.
Actual application restart/history/grant recovery is tested by browser/HTTP checks.

Requested normal PowerShell tests/benchmark write ignored `windows-tests.txt` and
`live-windows.json`; results remain pending. Kernel/mock successes are not substitutes
for live Ollama computation, repair, filesystem recovery or normal Windows evidence.

## Completion gates and limitations

- Complete final backend/lint/smoke and native/WSL browser reruns after hardening.
- Resolve/verify normal Windows filesystem and Windows-to-WSL behavior.
- Complete the full live benchmark, including independent specialist use. Investigate
  actual failures instead of accepting model claims.
- Review the full diff, commit/push and verify fresh CI. Git metadata writes and
  authenticated GitHub networking are sandbox-restricted; no new commit/push/CI
  result is claimed.

Execution requires verified Linux/WSL isolation; output arrives after completion.
Artifact parents must exist and multi-file publication is not transactional. HTTP
is bounded credential-free HTTPS text. MCP processes require host trust and close
after calls; browser/GitHub/Fetch were evaluated, not provisioned. Stateful or
credentialed integrations, swarms, scheduling and autonomous tool generation remain
outside this implementation. See [operation/security limits](phase5a-tools.md).
