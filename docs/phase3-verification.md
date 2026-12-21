# Phase 3 verification

Executed on 2026-12-20, extending baseline `63cb1f7`. These are local results;
they are not a claim that the new GitHub workflow has run.

## Implemented boundary

A React/TypeScript/Vite messaging client uses the existing Python API, shared
engine and SQLite. Arogo proposes agents; a compact card presents the persisted
configuration and explicit Add/Decline actions. Approved agents appear in the
sidebar with deterministic original robot appearances and independent histories.
Built frontend files are served from the same loopback origin as the API.

Backend changes are limited to static delivery, additive history cursor/status
fields and readable startup during an unavailable local model. No migration,
engine, tool execution path, provider adapter or permission policy was replaced.
The original 131 behavior tests remain; three focused API tests were added.

## Executed deterministic checks

| Check | Environment | Actual final result |
| --- | --- | --- |
| `python -m pytest -q` | Native Windows Python 3.12.10 | 134 passed in 3.49s |
| `python -m pytest -q` | WSL Linux Python 3.14.4 | 134 passed in 3.17s |
| `python -m ruff check .` | Windows and WSL | Passed |
| `python -m ruff format --check .` | Windows and WSL | Passed; 36 files formatted |
| `python scripts/smoke_api.py` | Windows and WSL | Passed; real loopback HTTP, permitted tool, usage, validation and process restart |
| `npm run check` | WSL Node 22.22.1 | TypeScript and ESLint passed |
| `npm run build` | WSL Node 22.22.1 | Passed; bundled UI and runtime license notices |
| `npm test` | Native Windows Node 22.24.0 / Microsoft Edge | 6 passed in 20.2s |
| `npm test` | WSL Linux / Playwright Chromium | 6 passed in 45.7s |
| Wheel build, isolated target install and static/API smoke | Windows | Passed; packaged index, assets, notices and migrations; root/assets HTTP 200 and Pip addition HTTP 200 |
| `git diff --check` | Working tree | Passed |

Actual Python commands used `.local/windows-check/Scripts/python.exe` on Windows
and `.venv/bin/python` under WSL. Native browser commands used the installed
`C:/Program Files/nodejs/node.exe` with `node_modules/@playwright/test/cli.js test`
from `frontend`, and an absolute `AROGO_PYTHON` selecting the Windows verification
venv. These local environment paths are not application dependencies.

The WSL browser required libnspr4, libnss3 and libasound2t64. Their packages were
extracted into ignored `.local/browser-libs/root`, with a process-scoped
`LD_LIBRARY_PATH` for testing. No global library or sandbox settings were changed.
The corresponding browser command was:

```sh
cd frontend
LD_LIBRARY_PATH=/mnt/c/Users/Cman6/Arogo/.local/browser-libs/root/usr/lib/x86_64-linux-gnu \
AROGO_PYTHON=/mnt/c/Users/Cman6/Arogo/.venv/bin/python npm test
```

CI uses Playwright's normal `install --with-deps chromium` on its Linux runner.
Windows browser tests use installed Edge. The frontend production build was
verified in Linux; a native Windows production build was not run against a fresh
Windows npm installation. Do not share platform-specific node_modules between
Windows and WSL; run `npm ci` in the system used for building.

The six browser cases exercise:

1. Welcome, chat, real working state, duplicate Enter prevention, exact JSON/API
   proposal comparison, approval, Euclid and Moss conversations, distinct characters,
   switching without history mixing, theme/identity/history recovery after restart.
2. Unavailable deterministic provider, visible durable error and successful recovery.
3. A 390px viewport, keyboard multiline input, reduced motion, raw HTML safety,
   blocked remote Markdown images and no horizontal page overflow.
4. Decline without activation and interrupted submission with draft reconciliation
   and exactly one persisted message after a deliberate resubmission.
5. Latest history first and earlier-page recovery beyond 100 rows.
6. Reload during a persisted running request, backend loss, stopped working animation,
   visible reconnect error, interrupted-run recovery and a successful new message.

All routine tests use deterministic inference with isolated temporary databases.
They do not contact Ollama or paid providers. Browser fixtures live only in tests;
the normal application CLI uses the existing Ollama provider.

## Verified live inference

The final native Windows Edge acceptance run used the actual application CLI and
the installed local `qwen3:4b` through the existing Ollama adapter. From `frontend`:

```powershell
$env:AROGO_PYTHON = 'C:/Users/Cman6/Arogo/.local/windows-check/Scripts/python.exe'
$env:AROGO_LIVE_MODEL = 'qwen3:4b'
& 'C:/Program Files/nodejs/node.exe' node_modules/@playwright/test/cli.js test --config playwright.live.config.ts
```

**1 passed in 52.8s** (test body 51.9s). The real browser greeted Arogo, requested
Euclid, inspected exact configuration matching the API, approved it, opened the
new conversation, received a correct mathematics reply, checked independent
history, restarted the app and recovered the identical history and appearance.
No browser page errors were observed. The approved profile had zero paid spending,
no skills, and only allowlisted addition or no specialist tools.

The creation request was: “Create a mathematics tutor named Euclid. Give Euclid a
120-second reply deadline for this local model.” The exact 120-second deadline is
asserted before approval. This is an explicit requested and reviewed configuration,
not an automatic override of model-proposed limits. Each execution remains bounded
by the existing engine, including its token, tool, step and time caps.

Successful final run accounting, persisted by the backend:

| Provider calls | Input tokens | Output tokens | API cost |
| --- | --- | --- | --- |
| 5 | 11,491 | 5,633 | USD 0 |

These are the successful run's totals, not totals for earlier attempts. Local
electricity/hardware costs are outside API accounting. No paid inference was used.
Live tests are opt-in and are not part of CI.

## Failures encountered and corrected or retained as limits

- Initial Ruff findings after late edits were fixed; final checks pass.
- The interruption regression first reproduced stale working state after a failed
  history refresh. Tracking reachability fixes the state; the regression now passes.
  Test-process teardown also now waits for close and clears the stopped handle.
- An initial live run completed UI assertions but its accounting step failed after
  a browser reload invalidated deferred response handles. Response JSON is now
  captured immediately, before navigation.
- Concurrent Windows live and Linux deterministic tests initially collided in a
  shared Playwright artifact directory. Both reported cleanup failures. Live tests
  now use a separate ignored output directory; final runs completed cleanly.
- One subsequent live Euclid reply reached the proposal's existing 10-second
  default and returned HTTP 504 `execution_timeout`. The live test now explicitly
  requests and reviews 120 seconds. Ordinary model proposals remain variable and
  may still need the user to request suitable limits; no backend default was raised.

## Rendered interface evidence

Inspected actual screenshots from browser interactions, including live model text:

- `.local/phase3/screenshots/01-welcome-light.png`
- `.local/phase3/screenshots/02-approval-light.png`
- `.local/phase3/screenshots/05-provider-error.png`
- `.local/phase3/screenshots/06-mobile.png`
- `.local/phase3/screenshots/07-live-approval.png`
- `.local/phase3/screenshots/08-live-euclid-light.png`
- `.local/phase3/screenshots/09-live-euclid-dark.png`
- `.local/phase3/screenshots/10-live-mobile.png`

Full JSON was expanded and compared before approval, then collapsed for the compact
approval screenshots. Light/dark desktop and mobile conversation layouts were
visually inspected. Screenshots, reports, temporary databases, wheel files and
verification environments are ignored generated artifacts and are not published.
Ownership and the stable character recipe are documented in `frontend/ASSETS.md`.

## Publication and remaining limits

The original four Windows/Linux Python CI jobs remain and a fifth Linux frontend
job adds type/lint, build and deterministic browser checks with uploaded evidence.
No new GitHub Actions result is claimed until publication is possible.

The verified existing remote is `https://github.com/Chibbs13/arogo.git`, on `main`;
the baseline commit is `63cb1f7`. GitHub CLI's authenticated user query was blocked
by sandbox networking, as was the Actions run query. The workspace policy makes
`.git` read-only: the scoped `git add` failed with `Unable to create
'.git/index.lock': Permission denied`. Nothing was staged. Publication
must use the provided normal PowerShell fallback. No new
commit or successful push is claimed by this local verification record.

No streaming, cancel UI, multiple chats per agent, editing of approved profiles,
desktop packaging, cloud provider or Phase 4 capability was added. Unsent drafts
do not survive browser closure. Character combinations are finite and can repeat.
Local model prose and configuration choices remain nondeterministic, and long
histories can reach existing context limits. The application remains loopback-only
and unauthenticated; it is not designed for network exposure.
