# Phase 1 architecture

This records the original foundation and subsequent Phase 2/3 additions below.
Historical exclusions describe their original phase, not later authorized work.

## Decision: one Python engine with a thin FastAPI boundary

Python 3.12+ provides asynchronous deadlines, SQLite and data modeling without an
orchestration framework. FastAPI provides validation, local HTTP access and OpenAPI
for the eventual messaging client. Pydantic is a direct dependency because profiles,
messages, provider responses and tool arguments use it throughout the engine.
Uvicorn serves the local API. Test and lint dependencies are development-only.

`Engine.send()` is the only conversation execution path. Agents are validated,
persisted configurations, not separate programs. There is one conversation per
agent in this phase. The API seeds Pip only if its identity is absent. Configuration
changes and conversation creation APIs can be designed when their UX is required.

## Decision: SQLite and explicit migrations

The standard-library SQLite driver avoids an ORM and database service. A packaged
SQL migration initializes schema version 1 transactionally; unsupported versions
fail visibly. Foreign keys, short transactions, ordered messages and a unique active
run per agent enforce state integrity. Inference never holds a database transaction.
SQLite stores profiles, messages, runs, normalized provider usage and tool receipts.
API errors include run IDs so the durable record can be inspected.

The API holds an operating-system file lock for the database for its entire lifespan.
Only one server process may own a database. On startup, abandoned runs become failed
with an `interrupted` error and in-flight tool receipts become interrupted; no work
is replayed. A successful final message is persisted before the API returns success.
Failed/cancelled run messages remain in the audit history but are excluded from
future inference context, preventing unmatched tool calls or abandoned user turns.

`Store` and `Engine` are trusted Python APIs, not a security boundary against code
running in the same process. An embedding application must hold `single_instance()`
across startup recovery and engine use, just as `create_app()` does.

## Decision: provider contract, deterministic demonstration

The provider protocol declares supported model IDs, tool capability, context size
and cost classification. Requests carry explicit output limits. Providers normalize
text, tool calls, finish reasons, request IDs and usage. Input accounting must give
a safe upper bound including instructions and tool schemas before a request.

The included `deterministic-v1` provider echoes text and recognizes exactly
`/add <integer> <integer>`. It is a protocol fixture, not language understanding.
One UTF-8 byte is one test token. Reported usage and exactly zero cost are persisted
per returned response. The engine checks actual usage against its reserved token
bound and reduces each request's output allowance to the remaining budget.

There is no model discovery, provider fallback, routing, retry policy or cloud SDK.
Missing providers, unsupported models/tools and unknown/paid costs fail explicitly.
Paid inference is disabled: configuration accepts only a zero-dollar cap. Paid
adapters require verified capabilities, operator spending approval, atomic shared
cost reservations and reconciliation before they can be enabled. This avoids
representing estimates, unknown costs or consumer subscriptions as free API access.

## Decision: typed, read-only tools and explicit grants

Tools are trusted code registered by the host. Every tool has input/output schemas,
a required permission, a risk class, idempotency metadata and a timeout. The current
tool is bounded integer addition. The host explicitly grants `arithmetic:add`;
an agent also needs `add` in its own allowlist. Both checks happen at execution.
Only authorized schemas enter a model request. Unknown tools, unexpected fields,
invalid types and excessive numbers are rejected. The whole response batch is
validated before any tool executes. Repeated call IDs cannot replay tools.

Tool output is bounded data. It cannot modify instructions or permissions. There
are no shell, filesystem, network, credential or external-write tools, dynamic
plugins, approval queue or skill execution. Those need concrete capabilities and
their own authorization boundaries before introduction. A downloaded project skill
is a development instruction, not a runtime permission grant.

## Decision: bounded, cooperative execution

Each run has hard provider-step, total-token, per-response-token, tool-call, context
byte, tool-output-byte and wall-clock limits. A step is one provider request. No
implicit retry consumes additional requests. Tools on the last permitted step may
complete, after which the run fails if no provider step remains for a final answer.
There are no agent loops outside this engine. Cancellation persists an explicit
cancelled outcome and prevents another model request.

Full history is preserved. Oversized context stops explicitly; no silent trimming,
automatic summarization or redundant inference occurs. Asynchronous deadlines are
cooperative: trusted providers and tools must yield and respect cancellation. They
cannot forcibly interrupt blocking native code. An untrusted-code sandbox would
require a separate design. Local SQLite operations have a one-second lock wait;
the wall-clock limit does not preempt synchronous database/file operations.

## Decision: local HTTP only; UI and packaging deferred

Bind Uvicorn to loopback, with one worker. Trusted Host and same-origin checks reduce
DNS rebinding and browser cross-origin access. There is no authentication, transport
encryption, multiuser isolation, or protection from other local processes. Runtime
databases contain plaintext conversations; filesystem access is the trust boundary.

React/TypeScript remains a reasonable future UI choice, but no frontend dependency
is needed now. Tauri is deferred until a browser messaging interface works and a
secured local API and desktop packaging requirements justify it. There are no
queues, services, schedulers, vector stores or delegation infrastructure.

## References checked

- [FastAPI request validation](https://fastapi.tiangolo.com/tutorial/body/)
- [FastAPI lifespan testing](https://fastapi.tiangolo.com/advanced/testing-lifespan/)
- [Python SQLite transactions](https://docs.python.org/3.12/library/sqlite3.html)
- [Apache-2.0 license text](https://www.apache.org/licenses/LICENSE-2.0.txt)

The user approved Apache-2.0. The six supplied project skills are included as
development guidance. No Dr. Eggbot/Pstack source code, scripts or assets were reused.

## Phase 2: master, proposals and one local provider

`Architect` owns proposal policy and its two registered tools; it does not execute
conversations. Arogo and every specialist call the same `Engine.send()`. The master
is seeded only after an operator explicitly enables a verified inference model.
Pip remains the offline starting point. Persisted profiles stay authoritative on
restart; an environment change cannot silently replace a master's model.

`read_catalog` returns bounded profile summaries without conversations, plus the
host's assignable tools, approved runtime skills and enabled model IDs. `create_agent`
validates a full `AgentConfig` and persists an immutable pending proposal. It grants
no authority. The human/operator API decision revalidates current capabilities and
permissions, then inserts the agent and approves the proposal in one SQLite
transaction. A unique proposed agent ID and the registry primary key prevent
duplicate identities. Exact retries are idempotent; conflicting profiles are denied.
Rejected proposals reserve their agent IDs in this deliberately small workflow.

The schema-2 migration adds only proposals. Effective, approved profiles continue
to live in `agents.config`, and no separate service or mutable profile cache is
introduced. Pending proposal drafts are not executable configurations. Specialist
creation cannot assign management tools or exceed the master's execution ceilings.
All creations require approval, including agents with no tool grants; this makes
the activation boundary visible and deterministic. This local, unauthenticated
API treats its caller as the operator, as in Phase 1; it is not a multiuser approval
system. Never expose it to a network.

`AgentConfig.skills` references host-approved, typed instruction entries. Missing
skills fail validation; assigned instructions enter only that agent's context.
The catalog is empty by default. The repository's six development skills are not
automatically imported or granted runtime capabilities. No skill authoring,
discovery, filesystem loading or generated skill infrastructure is added.

Ollama implements the existing provider protocol through HTTPX2, promoted from an
existing development dependency to a runtime dependency. No vendor SDK is needed.
The client disables proxy-environment inheritance and redirects; the adapter also
rejects redirects on each request. Only credential-free HTTP loopback endpoints
and installed local GGUF models are accepted. `/api/tags` and `/api/show` verify the
explicit model, digest, completion/tool capability and context capacity. Verification
is repeated before each model request; model replacement, cloud metadata and
unknown capabilities stop visibly. A trusted local Ollama process and its model
configuration remain part of the operator's trust boundary.

The adapter maps system/history messages, tool schemas, function arguments and
tool-result names to Ollama's native protocol. It uses non-streaming responses with
a 1 MiB transport bound, explicit `num_predict`, a context cap of at most 32,768
tokens, and cooperative deadlines/cancellation. Thinking is disabled only when
the model explicitly advertises `false` as supported. For thinking-only models,
bounded thinking data is retained in assistant history for tool-turn continuity;
it is not returned as the visible answer. Thinking consumes the output budget.
The master allows at most 8,192 output tokens per request; the initial 2,048-token
cap was insufficient for the observed local model's reasoning before a tool call.
Raw token usage is preserved; input preflight is a conservative byte estimate with
template headroom, not an exact tokenizer. An actual overrun fails before tool
execution and further inference. Arbitrary custom templates cannot be proven safe
by this estimate alone. There is no claim of exact pre-request token prediction.
API cost is exactly zero for local inference; electricity/hardware costs are outside
API accounting. Paid and unknown-cost providers remain disabled and the profile's
spending cap still accepts only zero.
Ollama does not provide request IDs in this response format; the adapter's request
IDs are local correlation identifiers rather than claimed provider-issued IDs.

Official provider references checked for Phase 2:

- [Authentication](https://docs.ollama.com/api/authentication): local API requires no key;
  local endpoints can also proxy cloud models, so loopback alone is insufficient.
- [Native chat](https://docs.ollama.com/api/chat): messages, tools, generation options,
  finish reasons and actual prompt/output usage.
- [Model details](https://docs.ollama.com/api-reference/show-model-details): capabilities,
  model architecture and context metadata.
- [Tool calling](https://docs.ollama.com/capabilities/tool-calling): function arguments
  and tool-result name mapping.
- [Thinking controls](https://docs.ollama.com/capabilities/thinking): discover supported
  values rather than assuming `think=false` suppresses thinking on every model.
- [Qwen3 4B](https://ollama.com/library/qwen3:4b): installed local model selected for
  the explicitly authorized verification; not a hard-coded provider default.

## Phase 3: one messaging client over the existing backend

React and TypeScript provide one shared conversation component for Arogo and
specialists. Vite builds static files; FastAPI serves the index and assets beside
the existing API. `python -m arogo --model <installed-model>` binds one Uvicorn
process to 127.0.0.1. Node is a build/development dependency, not another runtime
server. Built files are ignored in Git and included as Python package data when
the frontend is built before creating a wheel. The npm lockfile is committed.
Runtime dependency license texts accompany the bundle.

The backend remains the sole owner of profiles, permission grants, proposals,
conversation messages and execution. No new engine, provider, database schema or
tool path was introduced. UI state contains fetched snapshots, selected identity,
unsent drafts, request locks, scroll position and a theme preference. Only the
theme is in localStorage; the selected agent is a URL query parameter. Browser
reload restores actual backend history, not a parallel conversation store.

Approval displays the persisted configuration, including raw JSON instructions
and limits, then re-reads it before invoking the existing immutable decision API.
An agent appears only after registry refresh confirms backend activation. Decline
uses the same API; neither chat prose nor a client placeholder can activate an
agent. A model's final creation note is expandable because API-oriented prose may
repeat implementation details or approval advice; the actual structured proposal
is primary and the model's original response remains available.

History gained additive run status/error fields and newest/earlier cursor queries.
This avoids opening an old page of a long conversation and allows the UI to show
interrupted/failed runs after a reload without one extra request per message.
Tool payloads and model thinking remain persisted but are not rendered as chat
answers. No streaming is manufactured. Duplicate UI submissions are locked
synchronously. Failed sends reconcile with history before restoring a draft;
refresh never automatically repeats inference. Recovered running records are
polled while visible; loss of backend reachability stops the working animation
and exposes a refresh action.

Startup tolerates only unavailable/timed-out Ollama or a missing selected model,
keeping histories readable and returning an explicit provider health error.
The unavailable provider remains disabled until its normal verification succeeds
on a new user message. The existing engine then validates and executes the request.
Unsupported capabilities and mismatched persistent model preferences still fail
closed. Pip remains independent of the unavailable model. This narrow API change
is required to display provider failure in the app instead of losing the whole UI.

Existing host/origin checks remain active; no CORS relaxation is needed. The index
uses a same-origin content policy, disallows framing and avoids cached index files.
Markdown uses react-markdown's default safe URL handling, without raw HTML plugins;
images render as text to avoid remote tracking. Explicit links open separately
with noreferrer. There are no external fonts or image services. This is a local
application without authentication, not a remotely deployable privileged service.

Original SVG robot geometry has a fixed v1 recipe derived from persisted agent IDs.
Paired theme palettes and small shape/eye/antenna combinations distinguish agents
without inference or a second identity store. Combinations can collide; names
remain authoritative. Actual pending/running/error state drives expressions and
working animation; reduced motion disables animations. Ownership is recorded in
`frontend/ASSETS.md`.

React/react-dom serve the required UI, react-markdown safely renders model text,
Vite/TypeScript build it, ESLint checks it and Playwright exercises actual browsers.
No router, UI toolkit, global state framework, desktop wrapper or new Python
dependency was needed. The existing four backend CI jobs are preserved and a
Linux frontend/browser job uses a deterministic provider. Live local inference is
opt-in and separate from routine checks. Phase 4 work is excluded.

Official implementation references checked:

- [Vite guide](https://vite.dev/guide/): supported Node versions and static builds.
- [FastAPI static files](https://fastapi.tiangolo.com/tutorial/static-files/): mounting assets.
- [react-markdown security](https://github.com/remarkjs/react-markdown#security): safe defaults
  and the implications of plugins/custom components.
