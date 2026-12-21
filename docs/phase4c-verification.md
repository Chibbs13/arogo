# Phase 4C verification

Verified 2026-12-20 against the Phase 4B.1 baseline `ee602a0`. The operator confirmed
`git pull --ff-only origin main` completed with no advance before implementation.
The branch is `main`; the configured origin is `https://github.com/Chibbs13/arogo.git`.

## Implemented scope

- OpenAI Responses and Anthropic Messages through the existing provider contract,
  engine, typed tool registry, API and SQLite database. No dependency was added.
- Explicit provider/model choice, independent profile/context-sharing authorization,
  immutable operator decisions and price/capability review digests.
- Persistent cumulative application budget and per-run caps, both defaulting to $0.
  Atomic admission across agents; exact integer nanoUSD arithmetic; priced token,
  cached-read/write and reasoning usage; durable uncertain dispatch exposure.
- Same-origin About controls for budget/consent/revocation and provider-qualified
  model choice; measured spending and held exposure in existing run details.
- Migration 008 preserves identities, local defaults, histories, usage IDs,
  calibration, model preferences and voice preferences. Tests use synthetic data;
  the normal personal database was not opened or migrated for these checks.
- Local Automatic and bounded escalation remain local. Newly created agents cannot
  inherit spending or cloud defaults. No Phase 5 features were started.

## Executed checks

| Check | Actual result |
| --- | --- |
| Native Windows Python 3.12, `python -m pytest -q` | 254 passed in 12.70s |
| WSL Linux Python 3.14, `python -m pytest -q` | 254 passed in 8.87s |
| Ruff lint and formatting checks, both environments | Passed |
| `python scripts/smoke_api.py`, both environments | Passed: loopback chat, permitted tool, usage, validation and process restart |
| `npm run check` (TypeScript and ESLint), WSL Node 22 | Passed |
| `npm run build`, WSL Node 22 | Passed |
| Complete browser suite, native Windows Edge | 21 passed in 53.1s |
| Complete browser suite, WSL Chromium | 21 passed in 1.7m |
| Final focused cache/reasoning assertions, both Python environments | 2 passed each |
| Final focused failure/usage/restart-suspension assertions, both Python environments | 12 passed each |
| `git diff --check` | Passed |
| Credential-pattern scan of candidate source, tests, docs and frontend files | No matches; fake test credentials are explicitly labeled |

Windows Python is `.local/windows-check/Scripts/python.exe`; WSL Python is
`.venv/bin/python`. Browser tests select those executables with `AROGO_PYTHON` and
launch isolated loopback servers/databases through `frontend/tests/server.ts`.
WSL Chromium used the existing ignored `.local/browser-libs` library directory.
The dependency lockfile and Windows/Linux Python CI matrix are unchanged. Existing
CI runs all browser tests, including the two new cloud cases; the only workflow
change adds Phase 4C screenshots to the existing artifact upload.

The first runs exposed migration-fixture schema assumptions, an expected error-code
compatibility mismatch, and an accessible select-label problem. These were corrected;
the final suites above passed. No test was removed or changed to bypass enforcement.

## Evidence exercised

The 55 new backend cases use HTTP mock transports, not paid services. They exercise
both request protocols through the shared engine and real SQLite/tool execution:
zero caps, keys alone, missing consent, explicit-only model selection, cache and
reasoning normalization, signed/opaque tool continuation, metered invalid content,
tool denial, missing usage, timeout/cancellation, price expiry/change, unexpected
model/tier/cache lifetime, cap equality, concurrent cross-agent reservations,
idempotent settlement, durable holds, revocation between tool turns, profile/skill
changes, local recovery after suspension, secure client configuration, cumulative
accounting beyond SQLite aggregate range, and schema-7 preservation.

The browser exercises real rendering and interaction: review exact configuration,
approve a cumulative cap, enter a run cap, explicitly consent, select a cloud model,
receive a mocked reply, inspect cost, encounter a provider outage, restart with held
exposure intact, revoke and return to local selection. A second case presses Stop
on an in-flight mocked cloud request and checks the durable uncertain reservation.
All 19 previous browser cases also passed, including skills, separate histories,
agent creation, local selection, cancellation, dictation and local voice controls.

Rendered screenshots were inspected. Native Windows artifacts (ignored, synthetic
conversations only):

- `.local/phase4c/screenshots/01-cloud-approval.png`
- `.local/phase4c/screenshots/02-held-after-restart.png`

## Limits and unverified behavior

No credentials were provisioned, no API account/model access was inferred, and no
live OpenAI/Anthropic or paid inference request was made. These results verify
deterministic implementation behavior, not live protocol/account interoperability.
No live Ollama inference or physical microphone/speaker check was repeated for this
phase; the existing local behavioral suites passed.

Capabilities and rate ceilings are explicit host declarations with an expiry, not
automatic provider discovery. Reservations use the full model context and may reject
small budgets. Costs are calculated ceilings over measured tokens, not invoices.
OpenAI responses omitting cache-write counts remain uncertain, so some older/other
models are unsupported for settlement. Only standard-tier text/client tools and the
documented API-key flows are supported. Unsupported features fail visibly.

Potentially billed requests are never automatically refunded, expired, retried or
reconciled. Suspension has no automated reset. A disconnected client does not prove
remote cancellation; the server may complete and settle its request. Stop and timeout
paths preserve ambiguity. The caps apply to this database under reviewed provider
bounds, not other applications, taxes or an out-of-contract provider invoice.

## Publication

Implementation and verification are ready. The reviewed, explicitly scoped `git add`
failed: `Unable to create .../.git/index.lock: Permission denied`. Nothing was staged;
HEAD remains `ee602a0`. This sandbox exposes Git metadata read-only, so no new commit,
push or new GitHub CI run can be claimed. Publication must use normal PowerShell.
Do not interpret the baseline's earlier CI success as verification of this change.
