# Phase 1 architecture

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
