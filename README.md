# Arogo

Arogo is an original, local-first platform for persistent AI agents. Phase 1
implements its foundation: one bounded engine, agent profiles, durable conversation
history, explicit tool permissions, and a small local HTTP API.

**The included provider is a deterministic offline demonstration, not an AI model.**
There are no cloud adapters or paid inference calls. The master agent, model
routing, UI, scheduling, delegation and runtime skills are future work.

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
There is no profile editing API in this phase. A trusted Python caller can seed
another `AgentConfig`; every identity uses the same `Engine`.

State defaults to `data/arogo.sqlite3`, excluded from Git. Set `AROGO_DB_PATH` in
your shell to choose another file. `.env.example` documents the setting; Arogo
does not automatically load `.env`. Keep databases private: they contain conversations
and tool results. No credentials are needed or read by this implementation.

Each agent has one conversation. History is paginated with `after_id` and `limit`
(maximum 200). `GET /runs/{run_id}` exposes durable status, errors, provider usage
and tool receipts. Failures return an `error` object with a code, actionable message
and run ID when one exists. Failed runs remain visible in history but do not enter
later model context. Interrupted runs are marked failed on startup and never replayed.

Limits bound provider steps, total and per-response tokens, tool calls, context and
tool output bytes, and execution time. In the demo, one UTF-8 byte is one test token;
these counts are not estimates for a real model. All reported costs are exactly zero
for the deterministic provider. Paid and unknown-cost providers are rejected;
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

## Development and license

Read [AGENTS.md](AGENTS.md) and the relevant project skills under `skills/` before
changing behavior. Keep changes small, test observable behavior, and document
significant decisions. Phase 2 should add conversational agent creation through
the existing engine after a real provider contract and spending policy are verified.

Licensed under [Apache-2.0](LICENSE). Arogo is independent of Axiom and has no Axiom
dependency. Dr. Eggbot's conversational agent creation and selected Pstack engineering
principles inform the direction; no third-party artwork or implementation is included.
