# Phase 1 verification

Verified locally on 2026-12-20 using Python 3.14.4 in WSL on the Windows workspace.
No model credentials were configured. Ollama was installed but `ollama list` returned
no models. Live model inference and cloud tool calling remain **unverified**.
No paid inference was used.

## Actual checks and results

Commands below run from the repository root. In Windows PowerShell they were
invoked through `wsl --exec sh -lc 'cd /mnt/c/Users/Cman6/Arogo && ...'`.

| Check | Observed result |
| --- | --- |
| `.venv/bin/python -m pytest -q` | Final source run: 66 passed in 2.06 seconds; no warnings |
| `.venv/bin/python -m ruff check .` | All checks passed |
| `.venv/bin/python -m ruff format --check .` | Formatting check passed |
| `.venv/bin/python -m pip check` | No broken requirements found |
| `.venv/bin/python scripts/smoke_api.py` | PASS: loopback HTTP chat, permitted tool, usage, validation and process restart |
| `.venv/bin/python -m pip wheel --no-deps --no-build-isolation . --wheel-dir .local/dist` | Built `arogo-0.1.0-py3-none-any.whl` |
| Clean pinned install of the final built wheel; `python -m pytest -q` | 66 passed in 0.53 seconds against the packaged code |

A separate clean temporary virtual environment was created without system packages.
It installed `requirements-dev.txt`, then the wheel with `--no-deps`. Against that
final clean install: **66 tests passed in 0.53 seconds**, `scripts/smoke_api.py` passed, and
pip reported no broken requirements. The wheel was inspected and contains the demo
profile, SQL migration, LICENSE and NOTICE. Development scratch environments and
wheel artifacts are ignored; they are not project dependencies or runtime state.

The first run passed 63 tests with an upstream test-client deprecation warning.
The test dependency was updated to the supported HTTPX2 interface; the subsequent
66-test runs passed without that warning. Initial lint findings were corrected and
the actual formatted source passed lint. These earlier checks were not release passes.

## Acceptance evidence

| Requirement | Exercised behavior |
| --- | --- |
| Agent accepts messages and responds | Engine and HTTP tests; real Uvicorn returns the offline greeting |
| Persistent identity and history | New Store and API instances preserve profiles and messages; two independent Uvicorn processes recover identical history from one temporary database |
| Authorized tool through shared engine | `/add 2 3` returns `Result: {"sum":5}`, two provider usage records and a successful typed tool receipt |
| Unauthorized tool rejected | Agent or operator denial, unknown shell/file/email tools, invalid fields, types and numeric bounds; HTTP returns 403 for an ungranted tool |
| Limits stop execution | Step, tool-call, total-token, output-token, context-byte, tool-output-byte and wall-clock limits fail visibly; HTTP step-limit test confirms one provider request only |
| Provider errors visible | Failure returns HTTP 502 with safe actionable message and durable failed run ID; raw synthetic credentials do not appear in persisted errors or API results |
| No paid tests | Deterministic/scripted providers only; autouse fixture rejects socket connections during pytest; paid/unknown-cost providers are rejected before invocation |
| Independent agent scope | Two profiles use one engine with different grants and separate histories |
| Cancellation and recovery | Cancellation persists; interrupted work becomes failed/interrupted and is never replayed |
| Concurrency | Simultaneous SQLite claims yield one active run; a second API instance is refused before recovery can affect the first |
| Protocol and permissions | Invalid finish reasons/empty finals, duplicate calls, unauthorized batches, unsupported capabilities and model IDs cannot succeed or silently fall back |
| Local API boundary | Host and cross-origin checks, request validation, not-found errors and pagination |

The smoke script starts a loopback server on an ephemeral port with an isolated
temporary database, polls `/health` for readiness, exercises `/agents`, messages and
run receipts, stops the process, starts a second process against the same database,
and compares the recovered messages and run status. It always tears down child
processes and the temporary directory. It uses no model network endpoint.

## Review and release status

Direct review covered configuration validation, permission intersections, provider
and tool bounds, run transitions, database transactions, restart recovery and the
actual source. It identified the need for a single-instance database lock and led
to tests that prevent a second server from corrupting active-run recovery. Repeated
request construction was simplified. No additional orchestration framework was added.
The six supplied skills retain their original instructions; only line endings
and extra blank lines at EOF were normalized during the whitespace review.

Apache-2.0 was approved by the user. README, environment example, ignore rules,
license/notice, pinned development dependencies and CI configuration are prepared.
CI is configured for Linux and Windows on Python 3.12/3.14; remote CI and native
Windows checks have **not** run. Local verification is Linux/WSL on Python 3.14 only.

The initial commit is **blocked**: `git init -b main` succeeded, but `git add` failed
with permission denied creating `.git/index.lock`. The session's filesystem policy
allows only read access to `.git`; no attempt was made to bypass it. No commit hash
exists. No remote was configured or repository published. Git Credential Manager
could not access its credential store, so the authenticated GitHub account and
personal `arogo` destination have not been verified or confirmed by the user.

## Remaining limits and Phase 2

This verifies the offline foundational engine. It does not verify a live model,
paid accounting, native Windows file locking, remote CI or public publication.
The API is local, unauthenticated and limited to one server and one conversation
per agent. Deadlines require cooperative async providers/tools. There is no context
compaction or user-facing profile editing. See architecture decisions for details.

Phase 2 should first verify an explicitly authorized real provider and tool-call
contract, with spending reservations before any paid access. Then add conversational
agent creation through a master using controlled tools and validated proposals,
while reusing this engine and preserving user-controlled grants. No Phase 2 work
has been started.
