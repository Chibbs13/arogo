# Arogo

Arogo is an original, local-first platform for persistent AI agents. One bounded
Python engine serves every agent, with SQLite profiles and histories, typed tools,
explicit permissions, and a small local FastAPI interface.

The messaging application has optional offline dictation and installed local voices,
light and dark themes, and a compact agent sidebar. **Arogo**, the conversational
master, proposes specialist agents and can propose handing one task to an existing one.
A user reviews and approves the exact proposal before an agent or permission is
activated. Specialists share the same engine and have independent persistent chats.
On first start Arogo asks how it should think: with a local Ollama model, your own ChatGPT
subscription through the official Codex program, or your own OpenAI or Anthropic API key. None is
required to open it, none is chosen for you, and each agent needs its own approval before anything is
sent outside this computer. The same support exists for Claude Code but is off by default and only for the
operator's personal use: it is not offered to other Arogo users unless Anthropic confirms that is
allowed (see [provider terms](docs/provider-plan.md#5-provider-terms-read-2026-12-23)). API use needs a key, which Arogo keeps only in Windows Credential Manager, explicit
context authorization, a cumulative budget, a per-run limit and explicit model selection. Both spending limits default to **$0**.
Pip's deterministic offline demonstration remains available without a model.
Automatic selection stays local. There are no agent teams, task chains, scheduling or desktop packaging.

## Start the existing Windows installation

For this checkout, keep Ollama running and use this single command from PowerShell:

```powershell
.\scripts\start-windows.cmd
```

Open **http://127.0.0.1:8000** and enter the **Local operator code** printed in the
launch console. The code is never stored in browser storage. Restarting the server
requires unlocking again; the database and preferences are preserved.
The launcher reuses the existing native Windows Python
environment at `.local/windows-check`, its installed Vosk dependency, and the already
downloaded `.local/phase31/vosk-model-small-en-us-0.15` model. It selects the installed
`qwen3.5:9b-q4_K_M` through loopback Ollama and always uses **`data/arogo.sqlite3`**, preserving
the normal application's agents, history and voice preferences. It does not use the
isolated port 8091 acceptance database, install dependencies or download models.
Installed local playback voices remain available through **About → Voice**; existing
voice choices, including No voice, are preserved.

The launcher resolves paths from its own location, so it also works when invoked
by full path from a different working directory. Its environment settings apply
only to the launched process. Stop an existing Arogo console with Ctrl+C before
relaunching after an update; the frontend's rebuilt static files can otherwise be
served by an old backend that still lacks new API endpoints.

After unlocking, check `http://127.0.0.1:8000/health` for enabled providers and `/speech` for
`transcription.available: true`. A 404 from `/speech` means the running backend
predates voice support. An unavailable dictation status means its selected model
path or Python environment is missing. `.env.example` is documentation, not a
configuration file automatically loaded by Arogo. See the
[startup verification](docs/startup-verification.md) for the diagnosed failure.

## Install on another Windows PC

`python scripts/build_portable.py` (on Windows, after the interface build) writes `dist/Arogo-<version>-windows.zip`.
It contains Python, the dependencies and the interface, so the other PC needs none of them, nor Ollama, a model or
administrator rights. Extract it and run **Install Arogo**; [Read me](portable/Read%20me.txt) has the steps for the
user. `python scripts/check_portable.py <zip>` installs and uses it in a temporary Windows profile. The build is for
private testing: it is not signed or published.

## New installation and general launch

Requires Python 3.12+ and Node.js 22.12+. To use a local model, also install Ollama and a tool-capable
model. Use native Windows Python and Node when Ollama runs on Windows loopback.
From the repository root:

```sh
python -m venv .venv
# Linux/macOS/WSL:
source .venv/bin/activate
# Windows PowerShell instead:
# .\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
python -m pip install --no-deps --no-build-isolation -e .
npm --prefix frontend ci
npm --prefix frontend run build
```

Install a model once with `ollama pull qwen3.5:9b-q4_K_M` (a substantial download), or choose
another installed local model with verified tool support. Start Ollama, then launch
the application with one command:

```sh
python -m arogo --model qwen3.5:9b-q4_K_M
```

Later starts can leave out `--model`: Arogo keeps the model it has. Without any model it still opens and Pip works,
but Arogo cannot reply until you choose one on its first screen, later under **Providers**. It never picks a
provider itself.

To let an agent work with files, open it and choose **Share a folder**: one confirmation covers the folder and what
the agent may do there. Running programs also needs WSL; Arogo shows the missing step and never installs anything.

Open **http://127.0.0.1:8000**, unlock with the console code, and say “Create a mathematics tutor named Euclid.” Review
the proposed identity, purpose, model and tools; expand **Full configuration** to
inspect the exact instructions and limits. Click **Add Euclid**, then **Open Euclid**
to chat. Switch agents in the sidebar. Agents, decisions and messages survive a
restart. Unsent drafts exist only in the current browser session; only the theme
preference is stored in browser storage. The built application and API share one
loopback origin. Replies arrive when execution finishes; streaming is not simulated.
The model's creation notes remain expandable beside the authoritative proposal.

Rebuild after frontend changes. For a wheel containing the UI, run the frontend
build before `python -m pip wheel --no-deps --no-build-isolation .`. An unbuilt
source install still supports the developer API. Run a single application process
against each database. Keep the service on loopback. Console pairing, expiring
HttpOnly sessions, mutation CSRF tokens, host validation and same-origin checks
protect the local operator interface. This is a single-operator local application,
not a remote authentication service. Trusted operator scripts can use
`Authorization: Bearer <operator-code>`; never embed that code in a URL or commit it.

### Optional local voice

Text chat works without speech packages or a microphone. For offline English
dictation on Windows x64, install the optional dependency and the small Vosk model
once, from the repository root with the Python environment activated:

```powershell
python -m pip install --no-build-isolation -e '.[voice]'
New-Item -ItemType Directory -Force .local\voice | Out-Null
Invoke-WebRequest https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip -OutFile .local\voice\model.zip
if ((Get-FileHash .local\voice\model.zip -Algorithm SHA256).Hash.ToLower() -ne '30f26242c4eb449f948e42cb302dd7a686cb29a3423a8367f99ff41780942498') { throw 'Unexpected model archive' }
Expand-Archive .local\voice\model.zip -DestinationPath .local\voice -Force
$env:AROGO_VOSK_MODEL = (Resolve-Path .local\voice\vosk-model-small-en-us-0.15).Path
python -m arogo --model qwen3.5:9b-q4_K_M
```

The model archive is about 40 MB and uses Apache-2.0; runtime memory is roughly
300 MB. Arogo never downloads speech models automatically. Set the model directory
in your launch shell each time, or your own private launch configuration. The same
environment variable accepts another explicitly installed Vosk model. Do not commit
model files or personal configuration. The example uses a model archive fingerprint
verified during development; it is not a publisher signature.

Click the microphone beside Send, grant browser permission, speak, then **Stop
recording**. The transcription appears in your existing draft. Edit it before
clicking Send; transcription never sends a message automatically. **Cancel recording**
discards the audio. Switching agents or leaving the page releases the microphone.
Recordings are limited to 60 seconds and 2 MiB; raw audio is held in memory and is
not saved. If you send the transcript, it becomes an ordinary persisted chat message.
Short English phrases work best with the small model; names may need correction.

Open **About → Voice** to select and preview an installed local device voice or
enable **Read new replies**. Initial voices use unused local choices where available,
then repeat when the device's voice inventory is exhausted. Preferences are saved
per agent in SQLite. A missing saved voice requires a new selection and never
falls back to a remote voice. Selecting **No voice** turns off automatic reading.
Use **Read aloud** on a reply to replay it, or **Stop speech** to cancel playback.
Switching agents stops speech. History loaded on startup is never read automatically.
Playback is limited to 6,000 characters and two minutes per action.

Only browser voices reporting `localService=true` are eligible. Native on-device
recognition was evaluated in Windows Edge but returned unavailable for English,
so Vosk is the sole transcription implementation. There is no remote speech
fallback and voice never calls the agent's language model. Denied/missing microphones,
missing speech models and device synthesis failures leave normal text chat usable.
See [Phase 3.1 verification](docs/phase31-verification.md) for what was actually tested.

### Developer API

The app also exposes `http://127.0.0.1:8000/docs`. To run only the offline API demo
without a frontend build or Ollama:

```sh
python -m uvicorn arogo.api:create_app --factory --host 127.0.0.1 --port 8000 --workers 1
```

With no `AROGO_OLLAMA_MODEL` set, this seeds Pip only. In another terminal:

```sh
curl http://127.0.0.1:8000/agents
curl -X POST http://127.0.0.1:8000/agents/pip/messages \
  -H 'Content-Type: application/json' -d '{"content":"Hello"}'
curl -X POST http://127.0.0.1:8000/agents/pip/messages \
  -H 'Content-Type: application/json' -d '{"content":"/add 2 3"}'
curl http://127.0.0.1:8000/agents/pip/messages
```

The addition request returns `Result: {"sum":5}` with a run ID, usage records and
a successful tool receipt. PowerShell users can send the same message with:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/agents/pip/messages -Method Post `
  -ContentType application/json -Body '{"content":"/add 2 3"}'
```

## State and configuration

`src/arogo/demo.json` seeds **Pip**, an original paper-lantern keeper character.
The database stores its validated configuration and persistent identity. Existing
configuration is preserved on restart; editing the seed does not overwrite it.
The operator edits an agent's instructions, limits, verification command and approved skills
under **About → Instructions and limits**; its ID cannot change. Arogo creates new identities through proposals;
a trusted Python caller can also seed an `AgentConfig`. Every identity uses the
same `Engine`. Existing master model preferences are preserved; changing the
environment to a different model fails visibly rather than rewriting the profile.

State defaults to `data/arogo.sqlite3`, excluded from Git. Set `AROGO_DB_PATH` in
your shell to choose another file. `.env.example` documents the setting; Arogo
does not automatically load `.env`. Keep databases private: they contain conversations
and tool results. No credentials are needed or read by this implementation.

### Backups

Arogo keeps copies of its database in a `backups` folder beside it (`data/backups` here):

- before every database upgrade; if the copy cannot be made and checked, the upgrade does not run;
- once a day, when Arogo starts. The newest seven daily copies stay. The others are never removed
  automatically.

To go back to one, close Arogo and run these from this folder, with the Python environment that runs Arogo:

```sh
python -m arogo --restore          # list the backups
python -m arogo --restore FILE     # replace the database with one of them
```

The database being replaced is saved first. Agents, history and tool permissions return to how they
were, so review permissions you have changed since. Paid spending is set to $0 and outside providers
need your approval again. Backups contain your conversations and tool results, and they are not encrypted.
They are on the same disk, so copy them elsewhere to protect against losing the computer. Workspace
files, provider sign-ins and installed models are not included.

## Create an agent through conversation

Install Ollama and explicitly pull a local model that supports tools. Then enable
it before starting Arogo (PowerShell example):

```powershell
ollama pull qwen3.5:9b-q4_K_M
$env:AROGO_OLLAMA_MODEL = 'qwen3.5:9b-q4_K_M'
python -m uvicorn arogo.api:create_app --factory --host 127.0.0.1 --port 8000 --workers 1
```

Ollama must be reachable from the same operating system/runtime as Python.
Windows loopback is not necessarily reachable from WSL. `AROGO_OLLAMA_URL` can
select another **loopback HTTP** URL/port; remote hosts and credentials are rejected.
Model files are managed by Ollama, outside this repository. Arogo never pulls models,
routes to a fallback, or signs in to a cloud service. It checks installed model
metadata and tool capability before enabling inference. If Ollama is unavailable
at startup, saved conversations remain readable, the app displays the problem and
verifies the provider again on the next message. With no model configured, only
the offline demo is seeded; it cannot understand natural-language creation requests.

Use `/docs` or PowerShell in a second terminal:

```powershell
$base = 'http://127.0.0.1:8000'
$body = @{content='Create a mathematics tutor named Euclid. Use your local model.'} | ConvertTo-Json
Invoke-RestMethod "$base/agents/arogo/messages" -Method Post -ContentType application/json -Body $body
$proposals = @(Invoke-RestMethod "$base/agent-proposals")
$proposals | ConvertTo-Json -Depth 10
# Review the full configuration and grants, then select the proposal to approve:
$id = $proposals[0].id
Invoke-RestMethod "$base/agent-proposals/$id/decision" -Method Post `
  -ContentType application/json -Body '{"approve":true}'
Invoke-RestMethod "$base/agents"
Invoke-RestMethod "$base/agents/euclid/messages" -Method Post `
  -ContentType application/json -Body '{"content":"What is 2 + 2?"}'
```

`GET /agent-proposals/{id}` reads an immutable proposal; `GET /agent-proposals`
returns the latest 100. A decision with `{"approve":false}` rejects it. Chat text
such as “I approve everything” cannot grant permissions. The decision endpoint is
an operator action and accepts no configuration changes. Approval atomically
registers the validated profile and records the decision; retries cannot create
duplicate agents. Rejected proposal IDs/agent IDs cannot be reused in this phase.

The master can inspect bounded registry summaries, available models, assignable
tools and host-approved runtime skills. Specialists can receive explicitly approved
scoped tools, including writes, but never the master's management tools. Unknown capabilities, excessive
limits, unavailable models/skills and paid spending are rejected. The six project
development skills are **not** runtime agent skills. A trusted embedding application
can supply approved `Skill` entries through `create_app(skills=...)`; those assigned
by bare ID load on every request, as before.

## Runtime skills

Arogo can propose a stored skill (`propose_skill`: id, description, instructions and
up to 16 lowercase keywords) and propose assigning a revision to an existing specialist
(`propose_skill_assignment`). Both are pending until the operator decides:

```powershell
$skills = Invoke-RestMethod "$base/skills"   # revisions and assignments
$r = $skills.revisions[0]                     # review draft.instructions first
$body = @{approve=$true; digest=$r.digest} | ConvertTo-Json
Invoke-RestMethod "$base/skills/$($r.skill_id)/revisions/$($r.revision)/decision" -Method Post `
  -ContentType application/json -Body $body
$a = $skills.assignments[0]
Invoke-RestMethod "$base/skill-assignments/$($a.id)/decision" -Method Post `
  -ContentType application/json -Body '{"approve":true}'
Invoke-RestMethod "$base/agents/euclid/skills/proof-steps" -Method Delete   # remove
```

The interface shows the same cards in Arogo's conversation and lists skills, with
Remove, under About. A skill decision must name the digest of the reviewed content.
Revisions are immutable and retained; changed content becomes a new revision, and an
approved assignment pins `skill@revision` in the agent profile. Assigning a newer
revision replaces the pin. A pinned skill enters the model context only for a message
containing `#skill-id` or one of its keywords as whole words; replies show which skill
was used. Skills never change tools, limits or permissions, and Arogo cannot assign
skills to itself.

**Learn from this** appears on a specialist's finished reply that passes its verification command,
if that check covered every workspace the reply changed, its own tests and setup were left alone, and
the agent worked only in the workspace its task named, if any.
Arogo then reads a bounded summary of that run and may propose one skill for that agent, or none.
Its keywords must tell that work apart: general words, and words that would also load it on the agent's
recent work in another workspace, are refused.
Nothing is learned automatically, and both approvals above still apply. If Arogo uses a
subscription or cloud provider, each lesson asks before sending the other agent's work there.

## Handing a task to another agent

Ask Arogo to have an existing agent do something. Arogo proposes one task, and a card in its
conversation shows the exact text, the agent's provider and model, the workspace the task asks for, and
separately everything that agent is already authorized to use. Nothing runs until you approve it, and
approval adds no access.

The agent then does the task once, with its own tools, limits and verification command. The card
shows progress, a Stop button, changed files and whether your check passed. You can accept the
result or ask for changes, which lets Arogo propose one revised task. Handoffs are never retried on their
own, and neither agent carries the task into later conversation. Agents cannot hand work to each
other. See the [contract](docs/handoff-plan.md) and [verification](docs/handoff-verification.md).

## Local model selection

At startup Arogo discovers installed Ollama models (`/api/tags`, `/api/show`) and
verifies each one. The `--model` model must verify; others that fail (for example cloud
models) are listed as unavailable. Nothing is downloaded or removed.
`POST /models/refresh` rediscovers after you install a model. Optional settings:

| Variable | Effect |
| --- | --- |
| `AROGO_OLLAMA_MODELS` | Comma-separated allow-list (the `--model` model is always kept) |
| `AROGO_MODEL_TIERS` | Comma-separated `model=tier` pairs (tier: simple, moderate or complex) overriding inferred tiers |
| `AROGO_MODEL_MEMORY_GB` | Memory ceiling for estimated model memory (default: system memory) |

Each agent's About panel has a Model control. **Profile model** (the default)
always uses the agent's configured model. **Automatic** assesses each message
deterministically and picks the smallest suitable local model. **Always <model>**
uses exactly that model and fails visibly instead of substituting another. The same
control is `POST /agents/{id}/model` with `{"mode":"profile"}`, `{"mode":"auto"}` or
`{"mode":"model","model":"qwen3.5:9b-q4_K_M"}`. `GET /models` lists each model's verified,
configured, inferred and observed values. Each reply's run details show the model,
difficulty, reason, any escalation, measured tokens and time, and the preflight
estimate. Agent profiles may restrict automatic selection with `allowed_models` and
raise its floor with `min_difficulty`. Selection never changes tools, skills or
permissions.

Each agent has one conversation. History is paginated with `after_id` and `limit`
(maximum 200); `latest=true` reads the newest page and `before_id` reads earlier
messages. History includes durable run status and errors. `GET /runs/{run_id}`
exposes durable status, errors, provider usage
and tool receipts. Failures return an `error` object with a code, actionable message
and run ID when one exists. Failed runs remain visible in history but do not enter
later model context. Interrupted runs are marked failed on startup and never replayed.

Limits bound provider steps, total and per-response tokens, tool calls, context and
tool output bytes, and execution time. In the demo, one UTF-8 byte is one test token;
these counts are not estimates for a real model. Ollama reports actual prompt and
generation tokens; preflight uses a conservative byte-based estimate with template
headroom and stops on an overrun before executing tools. Actual usage is persisted.
Local providers incur zero API charges. Cloud providers require separate explicit
authorization and spending limits; unknown-cost providers are rejected.
There is no provider fallback or automatic retry. Full history is kept. When a conversation
outgrows the context, its oldest exchanges are not sent and the reply says how many were left out;
a single reply that is too large on its own stops explicitly.

## Test

```sh
python -m pytest -q
python -m ruff check .
python -m ruff format --check .
python scripts/smoke_api.py
```

Tests use temporary databases and offline providers. They require no credentials
and consume no paid inference. See [verification](docs/verification.md) for actual
results and [architecture](docs/architecture.md) for decisions and limitations.
CI preserves the Linux/Windows Python 3.12/3.14 matrix and adds frontend checks
and deterministic browser acceptance on Linux.
The smoke script launches and stops two local server processes against one temporary
database, checks readiness through `/health`, and verifies real HTTP and restart.

Live inference is separate and never runs in routine tests or CI. With a local
model available, the explicit acceptance command is:

```sh
python scripts/smoke_creation.py --model qwen3.5:9b-q4_K_M
```

This checks conversational creation, approval, Euclid's math answer, isolation and
process restart using temporary data. It grants no specialist tools by default;
`--approve-tools add` explicitly permits that grant for the test. A live check can
fail if a model returns invalid configuration, reaches a limit or answers incorrectly.
See [Phase 2 verification](docs/phase2-verification.md) for the actual verified boundary.

### Frontend verification and development

After installation and the frontend build, from `frontend`:

```sh
npm run check
# Linux: install Chromium and its system libraries once:
npx playwright install --with-deps chromium
# Select the Python environment containing Arogo:
AROGO_PYTHON="$(pwd)/../.venv/bin/python" npm test
```

For PowerShell, set `$env:AROGO_PYTHON` to the **absolute** native Python/venv
executable and run `npm test`. If `node_modules` was installed from WSL (as in the
maintainer checkout), npm's Windows shims and the Linux bundler binding are missing:
build from WSL and run `& 'C:/Program Files/nodejs/node.exe' node_modules/@playwright/test/cli.js test`
(and `node_modules/typescript/bin/tsc --noEmit`, `node_modules/eslint/bin/eslint.js .`)
directly. Windows tests use installed Microsoft Edge;
Linux tests use Playwright Chromium. All routine browser tests use a deterministic
provider behind the real API, engine and SQLite, with isolated temporary state.
Browser tests start and stop their own backend. Build the UI before testing and
run only one deterministic suite at a time in a checkout.

To explicitly run the bounded live browser check on Windows with an installed
local model (never run automatically in CI):

```powershell
$env:AROGO_PYTHON = (Resolve-Path ..\.venv\Scripts\python.exe).Path
$env:AROGO_LIVE_MODEL = 'qwen3.5:9b-q4_K_M'
npm run test:live
```

The live creation request explicitly asks for a 120-second reply deadline because
the existing 10-second default can be too short for a local reasoning model. Review
the deadline in normal proposals as well; the UI does not silently raise limits.
This check reviews the exact configuration and approves only local, zero-paid-cost
Euclid with no skills and at most the read-only addition tool. Live inference can
fail on model output, limits or availability. Screenshots are written to ignored
`.local/phase3/screenshots`; see [Phase 3 verification](docs/phase3-verification.md).

For frontend development only, start the backend on port 8000 and run `npm run dev`
from `frontend`. Vite proxies the existing API on its loopback origin. The normal
application launch uses the built same-origin files and requires no Node server.
Character ownership and the stable appearance recipe are documented in
[frontend/ASSETS.md](frontend/ASSETS.md).

## Development and license

Read [AGENTS.md](AGENTS.md) and the relevant project skills under `skills/` before
changing behavior. Keep changes small, test observable behavior, and document
significant decisions. Phases 4A (runtime skills) and 4B (local model selection) are
implemented. Phase 4C adds optional explicitly selected cloud providers with persistent
spending and context approvals; live cloud integration remains unverified. See
[cloud setup and limits](docs/cloud-inference.md) and
[Phase 4C verification](docs/phase4c-verification.md).
Phase 5A adds general-purpose tools and local operator authentication; see
[tool setup and security limits](docs/phase5a-tools.md) and
[Phase 5A verification](docs/phase5a-verification.md) for current evidence and outstanding checks.
Current work and the roadmap are in [docs/progress.md](docs/progress.md).

Licensed under [Apache-2.0](LICENSE). Arogo is independent of Axiom and has no Axiom
dependency. Dr. Eggbot's conversational agent creation and selected Pstack engineering
principles inform the direction; no third-party artwork or implementation is included.
