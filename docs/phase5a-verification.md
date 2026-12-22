# Phase 5A verification — in progress

Resumed 2026-12-21. The feature branch `phase5a` contains published checkpoints
`2568dee` and `f0f3b4fa9ca953816bf9228d389d4d6e9a7393ab`; GitHub's public branch
API independently matched the local head before this milestone changed source.
Its [CI run](https://github.com/Chibbs13/arogo/actions/runs/50915620342) succeeded,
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
still pending; no new commit or CI result is claimed until verified. The last
staging attempt failed creating `.git/index.lock` with Permission denied. Ignored
test logs and source-patch backups are preserved under `.local/phase5a/`. No sandbox
protection was bypassed. This closes only Phase 5A.2, not all of Phase 5A. Do not
merge main, begin Phase 5B or expand this milestone's scope.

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
