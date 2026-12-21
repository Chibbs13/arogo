# Phase 5A verification — in progress

Resumed 2026-12-21. The last confirmed published checkpoint is
`ef1c229acc11b2e9a5e3d53dea8f800d907fc850` (Phase 4C). Its
[CI run](https://github.com/Chibbs13/arogo/actions/runs/50740923295) was verified
successful through GitHub's public API. The native baseline ran **254 tests
successfully**, plus lint/format/API restart smoke. Interrupted Phase 5A work was
preserved and extended without reset or duplicate implementation.

Phase 5A is **not yet declared complete or published**. Verification uses disposable
state; no production database was opened/migrated, credentials provisioned, paid
inference performed or Phase 5B work started.

## Backend and infrastructure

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
