# Arogo

Arogo is an original, local-first platform for persistent AI agents. One bounded
Python engine serves every agent, with SQLite profiles and histories, typed tools,
explicit permissions, and a small local FastAPI interface.

Phase 2 adds **Arogo**, a conversational master that proposes specialist agents.
A user reviews and approves the exact proposal before an agent or permission is
activated. Specialists share the same engine and have independent persistent chats.
Real inference uses an explicitly selected local Ollama model; paid/cloud inference
is disabled. Pip's deterministic offline demonstration remains available without a model.
There is no automatic model routing, frontend, scheduling or delegation.

## Install and run

Requires Python 3.12 or newer. From the repository root:

```sh
python -m venv .venv
# Linux/macOS/WSL:
source .venv/bin/activate
# Windows PowerShell instead:
# .\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
python -m pip install --no-deps --no-build-isolation -e .
python -m uvicorn arogo.api:create_app --factory --host 127.0.0.1 --port 8000 --workers 1
```

For a runtime-only install use `python -m pip install .` instead of the two install
commands. Run a single application process against each database. Do not expose
this API to a network: Phase 1 has no authentication. Host validation and same-origin
checks reduce browser access risks; they are not an authentication boundary.

Open `http://127.0.0.1:8000/docs` for the API. In another terminal:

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
There is no profile editing API. Arogo creates new identities through proposals;
a trusted Python caller can also seed an `AgentConfig`. Every identity uses the
same `Engine`. Existing master model preferences are preserved; changing the
environment to a different model fails visibly rather than rewriting the profile.

State defaults to `data/arogo.sqlite3`, excluded from Git. Set `AROGO_DB_PATH` in
your shell to choose another file. `.env.example` documents the setting; Arogo
does not automatically load `.env`. Keep databases private: they contain conversations
and tool results. No credentials are needed or read by this implementation.

## Create an agent through conversation

Install Ollama and explicitly pull a local model that supports tools. Then enable
it before starting Arogo (PowerShell example):

```powershell
ollama pull qwen3:4b
$env:AROGO_OLLAMA_MODEL = 'qwen3:4b'
python -m uvicorn arogo.api:create_app --factory --host 127.0.0.1 --port 8000 --workers 1
```

Ollama must be reachable from the same operating system/runtime as Python.
Windows loopback is not necessarily reachable from WSL. `AROGO_OLLAMA_URL` can
select another **loopback HTTP** URL/port; remote hosts and credentials are rejected.
Model files are managed by Ollama, outside this repository. Arogo never pulls models,
routes to a fallback, or signs in to a cloud service. It checks installed model
metadata and tool capability before seeding Arogo. With no model configured, only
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
tools and host-approved runtime skills. Specialists can receive only host-granted
read tools, never the master's management tools. Unknown capabilities, excessive
limits, unavailable models/skills and paid spending are rejected. The six project
development skills are **not** runtime agent skills. A trusted embedding application
can supply approved `Skill` entries through `create_app(skills=...)`; only assigned
instructions enter an agent's context. No skill sourcing or generation is implemented.

Each agent has one conversation. History is paginated with `after_id` and `limit`
(maximum 200). `GET /runs/{run_id}` exposes durable status, errors, provider usage
and tool receipts. Failures return an `error` object with a code, actionable message
and run ID when one exists. Failed runs remain visible in history but do not enter
later model context. Interrupted runs are marked failed on startup and never replayed.

Limits bound provider steps, total and per-response tokens, tool calls, context and
tool output bytes, and execution time. In the demo, one UTF-8 byte is one test token;
these counts are not estimates for a real model. Ollama reports actual prompt and
generation tokens; preflight uses a conservative byte-based estimate with template
headroom and stops on an overrun before executing tools. Actual usage is persisted.
All supported providers incur zero API charges. Paid and unknown-cost providers are rejected;
there is no provider fallback or automatic retry. Full history is kept, but requests
that exceed context capacity stop explicitly rather than silently dropping history.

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
CI runs the same checks on Linux and Windows with Python 3.12 and 3.14.
The smoke script launches and stops two local server processes against one temporary
database, checks readiness through `/health`, and verifies real HTTP and restart.

Live inference is separate and never runs in routine tests or CI. With a local
model available, the explicit acceptance command is:

```sh
python scripts/smoke_creation.py --model qwen3:4b
```

This checks conversational creation, approval, Euclid's math answer, isolation and
process restart using temporary data. It grants no specialist tools by default;
`--approve-tools add` explicitly permits that grant for the test. A live check can
fail if a model returns invalid configuration, reaches a limit or answers incorrectly.
See [Phase 2 verification](docs/phase2-verification.md) for the actual verified boundary.

## Development and license

Read [AGENTS.md](AGENTS.md) and the relevant project skills under `skills/` before
changing behavior. Keep changes small, test observable behavior, and document
significant decisions. Phase 3 has not started.

Licensed under [Apache-2.0](LICENSE). Arogo is independent of Axiom and has no Axiom
dependency. Dr. Eggbot's conversational agent creation and selected Pstack engineering
principles inform the direction; no third-party artwork or implementation is included.
