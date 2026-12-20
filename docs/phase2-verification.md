# Phase 2 verification

Baseline: `5476c24` (`Fix Windows test compatibility`), 88 tests. The user reports
that its four Windows/Linux CI jobs passed. Phase 2 adds 43 offline tests without
removing or changing any of those existing behavioral tests.

## Implemented acceptance boundary

Arogo uses `read_catalog` and `create_agent` through the existing engine/registry
to produce a validated pending profile for Euclid. Until an explicit API decision,
Euclid is absent from the active registry and has no executable grants. Approval
revalidates current permissions and capabilities, then atomically persists the
agent and the proposal decision. The specialist uses the same engine and its
own history. A new application instance recovers both the profile and history.

The deterministic acceptance tests exercise this complete flow, including the
Ollama adapter's wire format via an HTTP mock transport. Scripted model responses
are fixtures, not evidence of natural-language understanding or live inference.

## Checks actually run

WSL, Python 3.14.4, against the modified source:

| Command | Observed result |
| --- | --- |
| `.venv/bin/python -m pytest -q` | Final source run: 131 passed in 2.84 seconds |
| `.venv/bin/python -m ruff check .` | All checks passed |
| `.venv/bin/python -m ruff format --check .` | 32 files already formatted |
| `.venv/bin/python -m pip check` | No broken requirements found |
| `.venv/bin/python scripts/smoke_api.py` | PASS: loopback HTTP chat, permitted tool, usage, validation and process restart |
| `.venv/bin/python -m pip wheel --no-deps --no-build-isolation . --wheel-dir .local/phase2-dist` | Built the Phase 2 wheel |
| Final wheel installed into `.local/phase2-package-final`; `PYTHONPATH=.local/phase2-package-final .venv/bin/python -m pytest -q` | 131 passed in 2.37 seconds, including the schema-2 migration |
| `git diff --check` | No whitespace diagnostics |

The initial Phase 2 extension was first checked against all 88 baseline tests;
all passed. During focused test development, three failures exposed an incorrect
catalog-shape assumption in the scripted test provider, which was corrected.
The resulting 43 new tests cover proposal/approval, exact idempotent retries,
simultaneous approvals, no partial registration, permission revalidation, specialist
isolation, approved skill scoping, migration, model metadata/remote rejection,
token usage normalization, finish reasons, response bounds, provider errors,
thinking-control discovery and continuation data kept out of visible answers.

Native Windows Python 3.12.10, after the operator installed pinned dependencies:

| Command | Observed result |
| --- | --- |
| `.local/windows-check/Scripts/python.exe -m pytest -q` | Final run: 131 passed in 3.36 seconds |
| `.local/windows-check/Scripts/python.exe -m ruff check .` | All checks passed |
| `.local/windows-check/Scripts/python.exe -m ruff format --check .` | 32 files already formatted |
| `.local/windows-check/Scripts/python.exe -m pip check` | No broken requirements found |
| `.local/windows-check/Scripts/python.exe scripts/smoke_api.py` | PASS: actual loopback HTTP and process restart |

Routine pytest runs retain the socket guard and use no real network model calls.
CI has not been weakened or changed; its original four-job matrix runs the full
expanded test suite. The opt-in live creation script is not run automatically.

## Live verification and environment

The user explicitly approved downloading `qwen3:4b` and bounded local checks, with
no paid API calls. `ollama pull qwen3:4b` succeeded. The installed model reports:

- Model ID/digest prefix: `qwen3:4b` / `359d7dd4bcda`.
- Size: approximately 2.5 GB; local GGUF, Q4_K_M, Qwen3 4B.
- Advertised capabilities: completion, tools, thinking.
- Advertised model context: 262,144 tokens; Arogo caps its requests at 32,768.
- No remote host/model fields were present in the observed model metadata.

Those are installation/capability observations, distinct from the live evidence below.
Official authentication, native chat, model-details and tool-calling documentation
was checked before implementation; references are in `architecture.md`.

The project Python environment is in WSL and cannot connect to the Windows-only
Ollama loopback endpoint. Windows' initial Python alias was inaccessible. A new
native Windows Python 3.12.10 installation was subsequently found and verified.
Its isolated `.local/windows-check` environment was created, but the sandbox
blocked pip's network connections. The user completed the scoped dependency
installation outside the sandbox, after which native checks and live inference ran.

The live command executed successfully is:

```powershell
& .\.local\windows-check\Scripts\python.exe scripts/smoke_creation.py --model qwen3:4b
```

It starts a real loopback Uvicorn server with isolated temporary state, asks Arogo
to propose Euclid, checks the immutable profile and the absence of activation before
approval, approves only pre-authorized grants (none by default), asks a math question,
then restarts the process and verifies the exact profile and history. It reports
actual usage and zero API cost. Every inference request remains subject to the
shared engine's step, tool, token and 120-second master deadline limits.

Observed final live result with Ollama 0.40.22 / local `qwen3:4b`:

- **PASS**: actual HTTP/API to shared engine to Ollama to controlled creation tool.
- Euclid was absent before approval, then registered with an independent empty chat.
- No specialist tools or runtime skills were granted by this test.
- Euclid answered `2 + 2` as `4`, with a brief explanation.
- A second Uvicorn process recovered the identical Euclid configuration and history.
- **3 real provider calls; 6,198 input tokens; 4,820 output tokens; $0 API charges.**

The first bounded 128-token direct provider probe reached `length` before a tool
call. It revealed that the installed tag advertises only `thinking.values=[true]`;
`think=false` does not suppress thinking for this model. The adapter was corrected
to respect advertised controls and retain required continuation data. The first
full acceptance attempt then stopped visibly at its 2,048-token output cap.
An isolated diagnostic confirmed thinking consumed that budget before any tool
executed. Increasing the master's explicit cap to 8,192 allowed the first tool
response at 3,861 generated tokens. A diagnostic's console printing also hit a
Windows CP1252 Unicode error after an HTTP 200; the shipped smoke script uses
ASCII-safe JSON output and passed. These failed/diagnostic runs are not counted
as passing acceptance checks. There were no automatic retries, fallback or paid calls.

## Release review and limitations

The existing engine, configuration source, tool execution path and permission
checks are reused. No second conversation loop, provider fallback, background
worker, frontend, scheduler or delegation path was introduced. HTTPX2 was already
a pinned dependency and is now also required at runtime. No new vendor SDK was added.

All agent activation requires an explicit local API decision. The API still has
no authentication and treats the local caller as operator. Input token preflight
is an estimate; actual Ollama counts are reconciled before tool execution. Rejected
agent IDs cannot be reused. Runtime skills must be supplied by a trusted host and
the default catalog is empty. Profile editing, skill generation and Phase 3 are
not implemented.

GitHub API access is blocked by sandbox networking. Staging the reviewed Phase 2
files failed with permission denied creating `.git/index.lock`. No Phase 2 commit,
publication or CI result is claimed. The completion response provides scoped
PowerShell commands for the existing `Chibbs13/arogo` remote. No sandbox controls
or credential storage were changed.
