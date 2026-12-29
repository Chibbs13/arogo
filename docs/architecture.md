# Arogo architecture

This records the original Phase 1 foundation and subsequent additions below.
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

The initial foundation had no discovery, routing or paid adapters. Later local
selection and Phase 4C additions are documented below; there is still no cloud SDK
or automatic paid fallback. Missing providers, unsupported models/tools and
unknown-cost calls fail explicitly.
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
host's assignable tools, approved runtime skills and enabled model IDs. It lists 20
agents at a time, with exact totals. `query` puts an exact ID or name first, then agents
whose ID or name holds every word; the rest still follow, because the query may be for a
tool, and an agent left out could look like one to create. `offset` pages past 20 agents.
The tool's inputs are unchanged on purpose: a subscription's consent is bound to them.
`create_agent`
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
tool-result names to Ollama's native protocol. It streams responses (see "Slow or stalled replies") with
a bounded size, explicit `num_predict`, a context cap of at most 32,768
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

## Phase 3.1: optional offline voice and restrained UI refinement

The Phase 3 layout, origins, API, engine and provider paths are preserved. Desktop
message text increases from 14px to 16px, sidebar robots from 42px to 48px, and the
thread maximum width from 784px to 848px. The standalone sidebar icon and composer
tagline are removed. The existing v1 ID-to-feature recipe remains stable while
paired palettes, ear outlines and expressions become easier to distinguish.

Native Windows Edge was probed first: its recognition API exposes `processLocally`
and `available`, but the explicit `en-US` local availability query returned
`unavailable`, not `downloadable` or `available`. Arogo therefore implements one
offline dictation path using optional Vosk 0.3.45 and a host-installed model path.
It never runs the browser's default recognition service or changes local processing
to false. Vosk's explicit path constructor avoids its automatic model downloader.
The small English model meets the present Windows requirement without FFmpeg,
PyTorch, another service or agent inference. Native Windows Python 3.12 model loading
and decoding were exercised with network socket connections denied. The optional
native dependency is not installed in routine CI.

Browser MediaRecorder captures only after an explicit click/permission request.
AudioContext/OfflineAudioContext decode and resample locally into mono 16-bit PCM
WAV at 16 kHz. Capture is capped at 60 seconds and 2 MiB. The only upload destination
is same-origin `POST /speech/transcriptions`; the backend bounds streamed bytes,
upload time, format, frame count and transcription length. A single nonblocking lock
rejects concurrent decoding with a visible busy error. Native decoding runs in the
existing request thread pool so the API remains responsive, with a cooperative
30-second deadline checked between quarter-second chunks. Individual native library
calls and model loading cannot be forcibly interrupted by that cooperative check.
No background service, queue, database audio field, audio file or speech history
was introduced. Native recognizers are per request; only the model is cached.

Stop/cancel/switch/page-hide paths release tracks and timers. A cancelled permission
request cannot dismiss the browser's permission dialog, but a late-granted stream
is immediately stopped. Cancelling transcription aborts the browser request and
discards its result; already-running bounded native decoding may finish in memory.
Transcripts enter the editable draft and are sent only through the existing send
action. Generation checks prevent a late result from entering another agent's chat
or overwriting a draft after cancellation. Audio and transcripts are not logged by
the application; transcripts persist as chat only after the user's Send action.

Device speech uses only `SpeechSynthesisVoice.localService === true`, rechecked at
each play action. There is no cloud synthesis fallback and a missing saved URI is
visible. A small voice section in About offers selection, preview and opt-in reading
of newly completed sends in this browser. Replay/stop controls share the same speech
function. Switching agents, beginning dictation or leaving the page stops playback.
Startup and fetched history never trigger speech. Playback is bounded to 6,000
characters and two minutes; long replies remain readable as text.

Migration 003 adds foreign-keyed voice preferences (URI and automatic-reading flag)
to the existing SQLite database. This is a presentation preference, not an agent
permission or another copy of AgentConfig. `GET /speech` reports configuration and
preferences; `POST /agents/{id}/voice` validates and stores operator choices.
The browser assigns an initially unused installed voice where possible and persists
the result. An explicit No voice choice stays off. Voice inventories differ by
device; selections can repeat or become unavailable. No browser-local preference
database, extra model routing or provider execution path is added.

The master gets concise naming guidance in its creation instructions and catalog:
preserve requested names, otherwise propose a short memorable name distinct from
existing agents. Catalog guidance also reaches already-persisted masters without
rewriting their profiles. Existing agent names, IDs and permissions are preserved.

References checked for this implementation:

- [MDN on-device recognition](https://developer.mozilla.org/en-US/docs/Web/API/Web_Speech_API/Using_the_Web_Speech_API#on-device_speech_recognition).
- [MDN local synthesis voices](https://developer.mozilla.org/en-US/docs/Web/API/SpeechSynthesisVoice/localService).
- [Vosk Windows installation](https://alphacephei.com/vosk/install),
  [model sizes/licenses](https://alphacephei.com/vosk/models) and
  [Windows x64 wheel](https://pypi.org/project/vosk/0.3.45/#files).
- [Vosk explicit-path loader](https://github.com/alphacep/vosk-api/blob/master/python/vosk/__init__.py)
  and [PCM decoding example](https://github.com/alphacep/vosk-api/blob/master/python/example/test_simple.py).

## Phase 4A: persistent, operator-approved runtime skills

Migration 004 adds `skill_revisions`, `skill_assignments` and a nullable `runs.skills`
audit column. Existing tables, profiles and conversations are untouched. A revision
stores the canonical `SkillDraft` JSON (id, description, instructions, at most 16
lowercase keywords) and its SHA-256 digest. Triggers reject content updates, a second
decision and deletion; reads recompute the digest and disable tampered content with
`skill_integrity`. Identical content returns its existing revision, so retries do not
create versions. Changed content becomes the next revision. No file, service or
vector store holds skills.

Skill operations do not reuse the agent-creation API because their semantics differ:
they neither create identities nor carry tools or limits. Arogo gets two propose-only
tools under a separate `skills:propose` grant. `propose_skill_assignment` may target
only existing specialists, never Arogo, so there is no self-modification path.
The operator approves a revision by naming the reviewed digest, then approves the
assignment. Assignment approval requires an approved, intact revision and, in one
`BEGIN IMMEDIATE` transaction, pins `skill@revision` in `agents.config.skills` and
records the decision. `agents.config` remains the single effective profile. A newer
revision replaces the pin for the same skill; the old revision is retained. Operator
removal only narrows a profile and needs no approval. Bare skill IDs keep their
Phase 2 meaning (host-supplied, always loaded), so existing profiles stay valid.

Selection is deterministic and adds no inference. A pinned skill loads when the
current user message contains `#skill-id` or one of its keywords as whole words.
Only that message is considered; a follow-up without a trigger loads nothing.
Loaded refs are recorded on the run and returned with history. Skill text is appended
to instructions under an "Approved skill" heading. Tool schemas still come only from
`allowed_tools` intersected with operator grants, so instructions that name a tool
cannot expose or authorize it.

Persisted masters created before this phase have exactly `read_catalog, create_agent`.
On startup with live inference, that exact profile receives the two propose-only tools
and the current host instructions through a compare-and-swap update. Name, personality,
model, limits and history are preserved; any other master profile is left unchanged.
The tools and guidance add about 2 KB to each master request.

### Follow-up: thinking from earlier runs is not resent

A live multi-step skill request after one full creation exchange reached `token_limit`.
With the model unloaded before each request (no prompt cache), Ollama counted 2,354
prompt tokens where the preflight estimated 24,568. Of the counted bytes, 53% was
thinking from the earlier run. Qwen3's template does not render it: one-token probes
counted 2,354 tokens with and without it. Thinking from the current run's tool steps
is rendered (4,177 vs 2,479 tokens), so it is real continuation context.

`Store.context` therefore omits `thinking` only from messages of earlier runs. The
history API and the database still contain it. Every visible message, tool call and
tool result is still sent in order, and `max_context_bytes` measures that sent context.
The one-byte-per-token estimate, reconciliation against actual usage and all limits are
unchanged, and no inference is added. With this change the same conversation completed
all three steps, with a peak estimate of 23,132 against 4,641 actual tokens.

Visible history is still counted as one byte per token, about 4.5 times actual for
this model. A long conversation therefore still stops explicitly near 30 KB of visible
text. Lifting that safely would need exact tokenization, which is not implemented.

## Phase 4B: deterministic local model selection

### Registry

`LocalModels` (in `ollama.py`) implements the existing provider contract for every
installed Ollama model. At startup, and only on explicit `POST /models/refresh`, it
reads `/api/tags` and verifies each model with the existing single-model adapter.
That adapter still re-verifies its own model before every request (Phase 2 rule).
Discovery never runs per execution step and never pulls, installs or deletes models.
The `--model` model must verify, and startup failure semantics are unchanged. Other
models that fail verification, such as cloud models, are listed as unavailable with
their error code.

Each `ModelProfile` separates its sources:

- **Verified from Ollama metadata:** context capacity (capped at 32,768), tool and
  thinking support, parameter size, quantization, family and file size.
- **Configured:** tier (`AROGO_MODEL_TIERS`), allow-list (`AROGO_OLLAMA_MODELS`) and
  memory limit (`AROGO_MODEL_MEMORY_GB`).
- **Inferred:** tier from parameter count (<2.5B simple, <10B moderate, otherwise
  complex; unknown sizes default to moderate), code or math specialty from the
  name or family, and a memory estimate of 1.2 × the file size.
- **Detected:** system memory, the default memory limit when none is configured.
  GPU memory is not detected.
- **Observed:** requests and output tokens per second, aggregated from measured
  `provider_calls`. These are informational and do not affect selection.

Structured output is not listed as a model capability. Tool-argument validity is
enforced by the engine instead.

The provider contract gains `model_capabilities(model)` and `profiles(provider_id)`.
The engine now checks the selected model's own capabilities rather than one
provider-wide value. No second engine, loop or inference path was added.

### Difficulty assessment

`routing.assess()` adds up explainable signals:

| Signal | Points |
| --- | --- |
| Code block | +2 |
| Coding request | +1 |
| Proof or advanced mathematics | +2 |
| Equation | +1 |
| Three or more requested parts or steps | +2 |
| Two requested parts or steps | +1 |
| Planning or analysis | +1 |
| Tool-assisted agent | +1 |
| Structured (nested) tool arguments | +1 |
| Estimated input above half of capacity | +1 |
| Message over 1,500 characters | +1 |

Totals of 0–1 are simple, 2–3 moderate and 4 or more complex. The agent's
`min_difficulty` raises the floor. Length and vocabulary are individual signals among
structural ones (tools, schemas, context and agent profile), so neither alone decides.
The signals are recorded with each run.

### Selection precedence

1. **Explicit user selection** (`mode=model`): exactly that model. If it is
   unavailable or incompatible, the run fails with `model_unavailable`; no other
   model is substituted.
2. **Profile model** (`mode=profile`, the default for every agent, including those
   existing before this phase): the agent's configured `model`, exactly as before.
3. **Automatic** (`mode=auto`). Hard filters run first: availability, the agent's
   `allowed_models`, verified tool support when tools are assigned, conservative
   input estimate plus a 1,024-token output reserve within capacity, and estimated
   memory within the limit. Among models whose tier meets the difficulty, the choice
   prefers a matching specialty, then thinking support for complex work, then the
   smallest file size. If no model is rated high enough, the highest-rated eligible
   model is used and the reason says so. With one eligible model the reason is
   "Only compatible local model".

Preferences are operator choices stored in `model_preferences` (migration 005), like
voice preferences. They are not profile edits. Selection runs once per run, costs
about 19 µs for eight models, adds no inference, and is recorded in `runs.selection`.
Selection cannot change tools, skills, limits or grants: schemas still come from
`allowed_tools` and operator grants, and pinned skills load exactly as in Phase 4A.
Arogo may propose `allowed_models` and `min_difficulty` in a new profile. Approval
validates that the listed models are enabled and include `model`.

### Bounded escalation

Escalation applies only in automatic mode, at most once per run, to a model with a
higher tier or larger size, or to a larger context for capacity failures. The causes are:

- invalid model output (`provider_protocol`);
- malformed tool arguments (`tool_arguments`);
- inference failure (`provider_failed`);
- the model becoming unavailable (`model_not_installed`);
- preflight context capacity, when it is the binding limit.

`tool_denied`, `duplicate_tool_call`, output-length, timeout and budget failures stay
fatal. Escalation happens only inside the model-request and validation block, before
any tool in that response runs. Earlier completed tool calls and results stay in
context and are never replayed. The escalated request uses the run's next normal
step, so the step, token, tool and time limits are unchanged. Each attempt's usage
is recorded, and the escalation's source, target and cause are stored with the run.
An identical failure is not retried on the same model, since temperature 0 would
reproduce it.

### Observability

`GET /models` lists the registry, memory limit and preferences.
`POST /agents/{id}/model` sets a preference; an explicit model is validated against
the profile's restriction and its capabilities. `provider_calls` now records
`duration_ms` (engine-measured) and `estimated_input_tokens` (the preflight upper
bound) beside the provider-reported tokens. History rows include the run's selection
and a usage summary. The UI shows these in a collapsible line under each reply, plus
a Model control and a local model list in About. Each value is labelled as measured
or estimated.

### Compatibility

`AgentConfig` gained optional `allowed_models` and `min_difficulty` with defaults,
so existing profiles validate unchanged. The Phase 4A master-upgrade compare-and-swap
now compares parsed profiles rather than JSON text, because older rows lack the new
default fields.

### Known limitations and future models

- Tiers are inferred from parameter count unless configured; that is a weak proxy,
  and a larger model is not assumed better for every task. Configure tiers for
  models whose quality is known.
- Assessment uses fixed heuristics and can misjudge requests. Profile mode
  bypasses selection entirely.
- Neither GPU memory nor current load is measured. The memory filter uses a file-size
  estimate.
- Because every model shares the 32K context cap, capacity escalation helps only when
  a model's native context is smaller than the cap.
- Escalation cannot help when only one model is installed.

A new local model becomes available after it is installed and either `POST
/models/refresh` or a restart. A future provider (Phase 4C) would implement
`model_capabilities` and `profiles` on the same contract and remain subject to the
spending policy.

## Phase 4B.1: conversation and runtime refinements

### Full conversations have their own message

Superseded by context compaction (below): full histories now leave out their oldest
runs instead of failing.

`context_limit` is persistent rather than temporary: once an agent's history exceeds its
byte limit, every later message fails the same way. The UI no longer groups it with
execution limits ("try a shorter or simpler request"). It says the conversation is full
and points to New conversation in the header. The backend messages say the same.

### New conversation: an operator-chosen context boundary

Migration 006 adds `context_starts(agent_id, after_message_id)`. `POST
/agents/{id}/conversation/new` sets the boundary to the agent's latest message, in one
`BEGIN IMMEDIATE` transaction. It is refused with `agent_busy` while a run is active,
so a running request never has its context moved. `Store.context` reads only messages
after the boundary. History, runs, usage and tool receipts are untouched and stay
visible; nothing is deleted, trimmed or summarized.

The boundary covers the model context only. Identity, profile, tools, skills, limits
and the 4B model preference are separate rows and do not change. Changing the model
choice does not move the boundary either. Phase 4B's assessment and context-fit
check use the first request built from `Store.context`, so they see only post-boundary
context.

The control is an endpoint, not a tool. No agent has it, and chat text or model output
cannot reach it. The UI puts New conversation in the agent header next to About, away
from the sidebar's New agent, and asks for confirmation first. A divider reading
"Earlier messages are not sent to <name>" marks the boundary. A failed run from before
the boundary no longer shows as the current error.

### Calibrated input-token estimates

**Precondition checked first.** On Ollama 0.40.22 with `qwen3:4b`, `prompt_eval_count`
stayed the full prompt size even when the prompt cache was hit:

| Request | Prompt tokens | Prompt time |
| --- | --- | --- |
| A, cold | 635 | 127 ms |
| A, repeated (cache hit) | 635 | 7 ms |
| A extended past its cached prefix | 658 | 12 ms |
| Extended, cold | 658 | 139 ms |

With tools and thinking enabled the counts were 754, 754, 777 and 777. So the measured
count is a safe base on this Ollama version. Providers opt in through
`Capabilities.prompt_revision`. The Ollama adapter sets it to the verified model digest;
the deterministic provider never sets it.

**Base selection.** Each provider call now records (migration 007) a prompt key, the
first, last and number of context message IDs it sent, and the estimate basis. The
prompt key is a SHA-256 of model, digest, instructions (including activated skills) and
tool schemas. The engine's `_estimate` takes the latest call with the same key from this
run or an earlier succeeded run whose whole context lies after the conversation start.
It uses that call only if its messages are exactly the first messages of the current
context.

**The estimate.** The base's measured prompt size plus the existing byte bound (bytes
plus 128 per message) for the messages added since. It never exceeds the conservative
formula. Earlier runs' thinking is not resent, so the real prompt can only shrink
relative to the base. Anything else falls back to the unchanged conservative formula:

- no base;
- a different model or digest, including the first step after an escalation;
- changed instructions or tools;
- a base before a new conversation;
- a provider without `prompt_revision`.

**Where it applies.** The same estimate drives the preflight, 4B's per-model context-fit
check (each candidate model gets its own estimate) and the per-reply figure in the UI.
The engine still fails a run whose actual input exceeds the estimate, before any tool
runs. No inference call or tokenizer is involved.

**Limitations.**

- The finding is version-specific. If a future Ollama reports cached prompts as fewer
  tokens, estimates could fall below actual, and Ollama truncates prompts over
  `num_ctx` silently. The engine's actual-greater-than-estimate check stops such a run
  after the request, so the probe in ignored `.local/token-calibration` should be
  repeated after Ollama upgrades.
- Added messages are still counted at one byte per token, so estimates stay several
  times above actual, except the base call's own response (below).

**The base call's own response (operator-approved, 2026-12-22).** The next step re-sends
the previous step's response, reasoning included. Counted in bytes, a 6,488-token
reasoning step made the next estimate 32,054 against 8,434 actual, so qwen3:4b's 32K
window left 714 output tokens and live runs ended with `output_limit`. When the base is
the latest model call of its run and the first added message is an assistant message,
that message is its response; Ollama measured those generated tokens (thinking included)
as `eval_count`. It is bounded by that output count plus 25% and 128 tokens, plus 64 per
model tool call, for re-rendering by the chat template; host-attached verification calls
and provider state are added in bytes; its byte bound stays the ceiling; a zero output
count is treated as no measurement. Every other
added message, including tool results, keeps the byte bound, and the actual-above-
estimate check still stops a run. The same table and code path; no new calibration.

### Stopping a reply

The send handler runs `Engine.send` as a task tracked per agent. A concurrent send
fails as `agent_busy` and never replaces the tracked task. `POST /agents/{id}/stop`
cancels that task. The engine's existing `CancelledError` path records the run as
`cancelled`. A tool in progress ends with a `failed` receipt ("Tool did not
complete."), as before, and nothing is retried.

Cancellation is not an `ArogoError` or an `Exception`, so 4B's escalation handler
cannot catch it. A stop during an escalated step ends the run with no further model
request. The send request returns `409 cancelled` instead of a server error. If the
request itself is cancelled (a client disconnect), its run is cancelled as before.
Stop is an operator endpoint only. The composer shows a Stop button in place of Send
while a reply is in progress.

### Deterministic skill revision order

`skill_revisions()` ordered by `created_at DESC, skill_id`. Two revisions of one skill
created in the same millisecond had no defined order, which made a Phase 4A test fail
intermittently on WSL. `revision DESC` now breaks the tie.

## Phase 4C: explicitly authorized cloud inference

OpenAI Responses and Anthropic Messages share a small HTTPX2 adapter with separate
wire normalization. They implement the existing provider contract and run through
`Engine._loop`, its token limits and tool registry. No SDK, second engine, routing
inference or background service is needed. Explicit provider-qualified preferences
reuse the existing selection flow. Profile/Automatic continue using the profile's
original free provider. Agent creation cannot inherit a spending cap (nor, before onboarding, a paid model).

Host configuration declares exact model IDs, text/tools/context/output capabilities,
standard-tier prices and their expiry. No account access or capability is inferred
from a model name. Credentials are read only for configured adapters, used as
server-side headers to fixed first-party HTTPS origins, and never persisted or exposed.
No cloud request occurs on startup. Both cloud egress and spending remain unauthorized
until separate operator API decisions. The existing loopback/same-origin trust boundary
is unchanged. [Cloud setup](cloud-inference.md) records protocol sources and limits.

Migration 008 preserves usage IDs, prompt calibration, preferences and all existing
state while extending the usage table. Agent limits still live in `agents.config`.
`Billing` owns price calculation, cumulative application policy, profile-bound cloud
grants, immutable operator decisions and per-request exposure in that same SQLite
database. Approval updates a run cap and its decision atomically. Monetary arithmetic
uses integer nanoUSD; decimal strings avoid float conversion at API boundaries.

Each paid request reserves full configured input context at the highest applicable
input/cache rate plus its bounded output, inside `BEGIN IMMEDIATE`. Admission checks
the application's total settled-plus-held exposure and this run's exposure. The
dispatch marker commits before awaiting HTTP. Actual token counts settle against the
price snapshot in the same transaction as the existing usage record. Unknown pricing
or usage cannot settle as free. Cumulative/run caps both default to zero and never
reset with conversation boundaries or restart. Concurrent agents share one budget.

OpenAI input usage includes cached reads and implicit 30-minute writes; Anthropic
normalizes uncached/read/5-minute-write/1-hour-write input into a non-overlapping total.
Reasoning is a subset of output. Missing OpenAI write counts remain uncertain; no
assumption of zero writes is made. Price ceilings must cover every applicable context
tier. Provider-specific signed/encrypted output items are bounded and persisted for
same-provider/model tool continuation; previous runs resend ordinary visible history
and tool records, omitting that continuation state. Local calibration is unchanged.

Cancellation, malformed/unmetered errors and restart retain potentially billed
dispatches as uncertain. No automatic retry, cloud escalation, hold expiry/refund,
reconciliation or suspension reset is introduced. Metered invalid answers and denied
tools still settle. Bound violations suspend cloud use; they do not erase charges.
The cap enforces dispatch under reviewed model/rate contracts, not a guarantee about
the provider's account invoice or unrelated clients. UI controls under About show
sharing scope, prices, exact profile, budgets and holds. They never receive keys;
model selection cannot create authority. Revocation is checked at every paid step.

## Phase 5A: one scoped tool gateway

Baseline: `ef1c229`. The Phase 4C provider contract, deterministic local selection,
integer monetary accounting and atomic reservations remain unchanged. Both spending
limits still default to $0. No live paid inference was authorized or performed.

| Baseline limitation | Phase 5A boundary |
| --- | --- |
| Name-only permissions | `ToolGrant` pins a tool manifest and operator-reviewed resource digests. Existing narrow unscoped tools retain their grants. |
| Assumed idempotency/read-only specialists | The existing `Tool` declares effects, idempotency, schemas, resource binding, limits and recovery. Scoped writes require exact approval. |
| Uncertain interrupted effects | Dispatch commits first; receipts retain arguments, scope digests, effects, definition version/digest and outcomes. No automatic replay. |
| HTTP-owned active tasks | Application-owned `RunManager` tracks the same engine tasks and cancellation/cleanup. No worker queue or scheduler. |
| Unauthenticated API | Console pairing/bearer secret, expiring HttpOnly sessions, mutation CSRF, host/origin/fetch-site checks and loopback binding. |

`agents.config` remains the sole effective profile. Optional `tool_grants` serialize
only when nonempty, preserving legacy profiles and their calibration/consent
representation. Resource records describe host authority, not another agent profile.
Approvals reuse the existing immutable operator decision log. Resource changes require
the expected digest, preventing stale overwrites.

`ToolRegistry.invoke` is the sole model-facing dispatch gateway. It validates typed
input and any pinned MCP schema, intersects captured and fresh grants, persists
dispatch, invokes the shared helper and validates/bounds output before recording
completion. Context checks after asynchronous boundaries enforce revocation.
Whole-batch schema/grant checks precede dispatch; live handles/server schemas are
checked at each invocation. Batch writes are not an atomic transaction.

Only explicitly classified known no-effect recoverable errors enter the existing
bounded loop as tool errors (missing files and read-only MCP errors). Unknown effects,
denials, malformed responses and limits stop the run. Errors after possibly
dispatched mutations stay uncertain. Repeated Stop/shutdown cannot cancel an
already-running cleanup a second time. Migration 009 preserves receipt IDs and adds
dispatch metadata/outcomes, resources, immutable capability proposals, own-agent
knowledge/FTS5 and execution records. Existing histories/preferences/billing remain.

Filesystem operations use no-follow directory descriptors on POSIX and ancestor
handles/reparse checks on Windows. Roots are identity-pinned. Literal bounded search,
paginated UTF-8 reads, exclusive temporary files, digest-guarded writes and read-back
verification replace model-based file processing. Traversal, links, credential and
runtime paths are denied. This does not lock out a malicious same-user editor.

Workspace approval reuses that same component policy on the requested root and
its canonical target, including every ancestor. Access rechecks both forms for
stored resources before opening handles, so old approvals or an ancestor moved
under a protected directory cannot bypass the policy. `.azure` and `.gnupg` are
protected both as roots and beneath workspaces. Denials do not save approvals or
perform file effects. Existing identity pins and no-follow/reparse checks remain.

Revoked resources or changed manifests invalidate their grants and stop a run
before inference rather than silently dropping a capability. The operator can
remove the stale tool grant to resume text chat, or review a fresh exact proposal.
This fail-closed behavior uses the existing gateway and proposal/revocation API.

Execution has one Linux/WSL backend, not an unrestricted Windows fallback. It checks
actual cgroup CPU/memory/PID ceilings before untrusted code, then uses bubblewrap
namespaces, no capabilities/new privileges and no network. Filtered input/system
libraries are read-only; bounded tmpfs holds writes. The host validates untrusted
exports and publishes the files a successful program changed against original digests. Entire
cgroups stop on cancellation and kernel runtime bounds survive application failure.
Missing isolation fails closed. Output is bounded and available after completion.

HTTPS resources bind origin/path/method and explicit data transmission approval.
Public-only DNS checks reject mixed/private/mapped addresses. A public HTTPcore
transport pins the checked address while retaining TLS hostname checks. Redirects
reauthorize every hop. No ambient credentials/proxies, decompression, executable
HTML, private destinations or automatic retries are enabled.

MCP reuses the pinned official SDK, with a byte relay bounding input before JSON
parsing. Already-installed stdio servers require explicit host-process trust,
tool allow-lists, effects and argument constraints. Namespaced tools bind one
resource in code and expose the server's original argument schema, avoiding a
redundant server/arguments wrapper for small models. Definitions are pinned and
rediscovered before invocation. Discovery/results/schema complexity are bounded;
sampling, credential elicitation and remote schema resolution are disabled.
Connections close after each call. Stateful browser workflows and credentialed
integrations are unverified; the approved Time reference integration is real.
Trusted MCP host software is not represented as an isolated agent computation.

Capability proposals store candidate and previous profiles immutably. Exact approval
checks digest, current profile, idle state, definitions and scopes in one write
transaction. Rejection/invalidity leaves authority unchanged. Creation normalizes
scoped names from grants if the redundant `allowed_tools` list is omitted, then
uses the same configuration model and approval; explicit conflicting lists fail.
No specialist types are hardcoded. New rights invalidate old cloud context consent
through the existing digest and cannot confer spending authority.

The UI reuses About, approval cards and run details for catalog/schema/scopes,
resource approval, grants, revocation and receipts. The backend owns decisions.
Browser verification also exposed a voice GET/save race: per-agent save revisions
now stop delayed reads from replacing a just-saved voice, and default selection
checks the current preference reference before issuing another write.

### Delegation boundary

One approved handoff at a time is implemented; see "Approved handoffs" below. It reuses
`Engine.send`, application-owned task lifetimes, durable run IDs, scoped grants and
billing. No nested runs, narrowed or inherited grants, parallel fan-out, worker loop,
scheduler, swarm or automatic tool generation is implemented.
Stateful MCP connections, if justified later, belong in its adapter, not another engine.

See [tool setup and limits](phase5a-tools.md) and
[actual verification](phase5a-verification.md).

## Context compaction: leave out the oldest runs

A persistent agent's history eventually outgrows its context. Previously every later
message then failed with `context_limit` until the operator started a new conversation.

`Store.context_rows` now takes a `fits` predicate. While it rejects the messages, whole
earlier runs are left out, oldest first, so tool calls stay paired with their results.
The current run is always included; if it alone is too large, the engine still stops
with `context_limit` ("this reply's own messages and tool results exceed the limit").
The engine supplies the predicate per step for the model in use: the byte limit, and
the provider's conservative input bound plus the output budget (at most half the
window) within the model window and the run's remaining token budget. Reserving the
full output budget matters for thinking models, which spend thousands of tokens
before answering.

Nothing is deleted or summarized; history stays visible, and the operator's New
conversation boundary still applies first. Which messages were sent is already
recorded per provider call (`context_first_id`, `context_count`).

Deliberately not done: model-written summaries. They cost inference, can lose or
invent facts, and the memory tools already keep durable facts. Reconsider only if the
benchmark shows a need. Known cost: the conservative Ollama bound (bytes + overheads)
overestimated a long history 6.7× (24,464 vs 3,677 actual tokens), so only 13 of 82
messages were sent. A tighter but still safe bound would let agents keep far more
history; it belongs to the frozen calibration area and needs a separate decision.

## Execution budgets: practical defaults, no master ceiling

New agents defaulted to 4 steps, 2 tool calls and 10 s, and `Architect.validate`
refused any specialist limit above the master's (6 steps, 4 tool calls, 120 s). Even a
two-file repair needs four or five tool calls, and a software task many more.

Defaults are now 20 steps, 20 tool calls, 600 s, 8,192 output and 262,144 total tokens
per run (maxima 100, 100, one hour). The master uses the defaults. The run's token
budget and wall-clock timeout are the real bounds; step and tool-call counts are
backstops; the operator can stop any run. A specialist's limits are a resource budget
shown in its proposal and approved by the operator, not authority, so the ceiling is
gone. Spending stays $0 and is still enforced. Stored agents keep their limits; the
operator changes them explicitly.

Measured honestly: on the benchmark the old caps were never the failing constraint
(no `tool_limit` or `step_limit` in any of the 204 task attempts recorded so far). The new
`multi_file_repair` task failed 0/3 before and after: the model fixed both defects but
claimed the tests passed without running them. The reform matters for real work and
the next milestone, not for these tasks.

## Agent settings: expose what exists

Every agent's About panel, master included, already offered model and provider choice
(`/agents/{id}/model`, with paid models only after cloud authorization), tool grants
and revocation, and skill removal. Two operator endpoints fill the gaps:

- `POST /agents/{id}/profile` edits purpose, personality, instructions and run limits
  with the existing compare-and-swap profile write, refused while a reply is running.
  The run spending limit stays as stored: only cloud authorization sets it, and any
  edit changes the profile digest, so paid use needs fresh authorization. Identity,
  model, tools and skills cannot change here; each keeps its own reviewed flow.
- `POST /agents/{id}/skills` assigns an approved skill revision, replacing any other
  revision of that skill. Like removal it is the operator's own act, so it writes the
  profile directly; the proposal ledger's `created_by` references agents.

Startup never overwrites operator edits to the master; it only adds missing
host-defined management tools to legacy profiles.

## Completion evidence and operator-defined verification

Small local models report results they never produced ("All tests pass" without a
test run). The answer is evidence, not text analysis.

- `runs.evidence(receipts)` derives, from receipts only, whether a run changed files,
  whether anything executed after the last change, and the last verification result
  (marked stale if files changed afterwards). `GET /runs/{id}` and history rows carry
  it; the UI shows it beside the answer.
- **One verdict.** `verification.passed` is only the command's own result. `verification.verdict` is
  the single answer to whether it verifies the work: `passed`, or the first problem found among
  `not_run`, `failed`, `outdated`, `unchecked` (files changed in a workspace the check did not
  cover), `outside` (checked, but not the workspace the task named) and `altered` (the check's own
  files changed). The card, the chat, learning and skill results all read it; none decides again.
  Without a check there is no verdict, and the chat says no check ran on the changed files,
  whatever else the agent ran.
  It never says the work itself is correct. `conclusive` says whether the result, pass or fail,
  speaks for exactly this work; only those count in skill results.
- **Coverage.** `Store.evidence` supplies the attempts a run revises and the workspace its task named.
  Workspaces are compared by the approval digest in each receipt, which holds the folder's path,
  identity and access. Two usable names for one folder therefore agree, without a live lookup and
  without changing either grant. A read-only name can neither write nor run a check. Nested folders
  count as different. A local tool that does not say where it wrote is `unknown` and never covered.
- **What is a file change.** Memory notes and external actions are not, so they neither start the check
  nor make a result stale. Their receipts are kept. `files` lists at most 20 for display, with
  `omitted_files`; every decision uses all receipts.
- `AgentConfig.verification` (`workspace`, `command`) is set by the operator in the
  agent's settings, only for a workspace its own `execution_run` grant covers. When a
  reply changed files and the model tries to finish, the engine calls `execution_run`
  through the normal gateway with ID `verify-N`: same authorization, isolation and
  receipt, no new authority, not counted as a model tool call. A pass ends the reply
  without another model call; a failure returns the real output to the model, at most
  three rounds. If the check cannot run, the reply ends and the evidence says so.
- Model tool calls cannot use the `verify-` prefix, so model output cannot pose as
  evidence. `verification` is omitted when unset, so existing profile digests (and
  cloud authorizations bound to them) are unchanged.

Not done: classifying claims in the answer text.

## Permission simplification (operator-approved, 2026-12-22)

Four changes, each behind a regression test that held before and after; no new
permission abstraction and no second authorization path.

- **Registration is the host grant.** `ToolRegistry.operator_grants` duplicated
  registration: the application added every registered tool's permission to it, so it
  never changed a decision. It is removed. `tests/test_permissions.py` records the
  gateway decision for every tool in the assembled application (unlisted, listed
  without grant, stale grant, exact grant, unverified isolation) and passed unchanged
  across the removal. Withdrawing a tool from the host still denies it at run time and
  at approval. Earlier sections that say "operator grants" for schemas now mean
  `allowed_tools` plus exact `tool_grants` only.
- **Grants approve authority, not prose.** `Tool.digest()` covers the manifest
  without `purpose` and `guidance`: schemas, capability, resource binding, effects,
  idempotency, timeout, output limit, cancellation/recovery and version still count.
  Rewording a description no longer invalidates grants; any other change does.
  Receipts record this digest. At startup, a stored grant whose digest is the old full
  manifest digest of the tool registered now is rewritten to the new digest: it was
  approved for exactly that definition. Every other digest stays stale (fail closed),
  including pending proposals made before the change, which need a fresh request.
  Rewriting a profile changes its digest, so a cloud authorization bound to it needs
  renewal; spending stays $0.
- **Isolation verifies itself.** Each start runs the existing probe in a background
  task. Until it proves isolation, and after any failure, unexpected error or
  shutdown mid-check, `execution_run` is unavailable and not assignable. The manual
  endpoint remains for retrying. Routine tests stub the probe at its one seam
  (`ExecutionBackend.startup_check`), which leaves execution disabled, as before.
- **Workspace access is granted as one proposal.** The UI lets the operator pick a
  workspace and any of Read (`file_list`, `file_search`, `file_read`), Write
  (`file_create`, `file_edit`) and Execute (`execution_run`, `execution_status`,
  `execution_output`). It sends the existing multi-tool `/tool-proposals` request of
  individual exact grants, keeping each tool's other current workspace scopes. Levels
  are presentation only: the backend still sees separate grants, a table shows each
  level per workspace on the approval card and the agent, and single tools can still
  be revoked. Write and Execute are disabled for read-only workspaces, Execute while
  isolation is unverified.

Unchanged and still explicit: agent creation, resource approval (workspaces, HTTPS,
MCP host trust), every tool grant, spending and cloud context sharing.

## Persistent sandbox workspaces (operator-approved, 2026-12-22)

The approved workspace resource is the persistent workspace: its files live on the
host, outlive conversations and restarts, and are reached only through the existing
grants and gateway. No second store, engine or orchestration path was added.

- **Publication (chosen over a read-write bind mount).** Execution still runs on a
  staged copy in tmpfs. After a successful run the host copies back every regular
  file the program created or changed, within count and size limits, after
  revalidating each path and checking that no workspace file changed meanwhile. The
  model-declared `artifacts` list is removed. The sandbox never writes host disk, so
  links, special files, partial writes on cancel and Windows drive semantics cannot
  reach the workspace. Deletions are reported, not applied.
- **Dependencies (offline toolchains, chosen over registry installs).** python3 with
  pytest and node are mounted read-only; the process limit is 64 and swap is off, so
  the 256 MiB memory limit is real. Installing packages from a registry would be a new
  external-network path with its own approval; it is not part of this milestone.
- **Preview (sandboxed frame, chosen over a second origin).** `/workspaces/{id}/preview`
  returns a capability URL whose token is an HMAC of the workspace's approval digest
  under a key that rotates on login and logout; re-approval or a new session ends it.
  The frame has no `allow-same-origin` and the response CSP repeats the sandbox, so
  the page has an opaque origin: no cookies, storage, parent access or API access,
  and `connect-src 'none'`. The preview route serves only GET/HEAD of regular files.
- **Views.** Files, file content and the per-agent execution list are read-only
  operator views of approved workspaces and receipts; they grant no tool authority.
- **Interface.** The workspace panel (Preview, Files, Terminal) appears only for an
  agent with an active workspace grant. Running replies show their real receipts as
  steps; completion evidence lists the files a reply changed.

The `execution_run` and `file_create` authority changed, so their earlier grants are
stale and fail closed until re-approved; no stored data changed shape.

## Default local model and selecting another (2026-12-22)

- **Tool schemas for Ollama.** The adapter repeats a referenced definition's `type`
  beside a top-level `$ref`, because Ollama converts untyped tool arguments by it. This
  is wire format only: registered schemas, grant digests and validation do not change.
- **Reasoning.** Off when a model offers it, except models in `REASONING_MODELS`, which
  measurably need it for tool calls. An entry needs recorded evidence.
- **Master model.** Starting with another verified local model moves the saved master to
  it, changing only its model and the model its instructions name. Previously startup
  refused. An unverified model, or any provider change, is still refused.
- **Argument errors** name the full path, error kind, expected shape and received JSON
  type, never the value.

## Subscriptions through official CLI programs (operator-approved, 2026-12-23)

A subscription CLI is used as a **model, not an agent**. `ClaudeCli.complete()` runs one
Claude Code turn and `CodexCli.complete()` one unsaved `codex app-server` thread, with the
program's own tools, settings, memory and sessions off. Both extend `SubscriptionCli`, which
holds the limits, safety check and reply rules. Requested tools become ordinary `ToolCall`s, so
the engine, gateway, grants, receipts and budgets are unchanged. Malformed replies are refused,
never repaired or retried.

- **Claude tool requests are native.** `cli_tools.py` is a list-only MCP server that shows the
  agent's tools with their schemas. Claude Code is denied permission to run them, the turn ends
  after one model request, and Arogo reads the requested call as data. The first design asked
  for calls inside a JSON reply; live, Claude Haiku ignored that in 12 of 13 requests and called
  the tool directly with untyped arguments.
- **Codex tool requests are native too** (2026-12-25). Codex tells its model exactly which tools
  exist, so with the JSON reply `gpt-6-luna` often answered that its tools were unavailable.
  The agent's tools are now Codex `dynamicTools`, which only the host can run. Arogo never
  answers a call: once the reply has finished streaming it interrupts the turn and passes the
  calls to the engine as data.
- **Internal Codex dependency.** Knowing that a reply has finished, and counting the requests
  within a step, relies on `experimentalRawEvents`, an app-server option OpenAI marks "for
  internal use only". It can change or go in any Codex release, and Codex updates itself outside
  Arogo's control. Tested offline with the real program (2026-12-26):

  | If a Codex version... | Then |
  |---|---|
  | rejects the option | the safety check fails; that version is disabled |
  | accepts it but sends no raw events | same. Before 2026-12-26 this passed, silently losing the request bound |

  Disabled means that no conversation is sent, agents set to ChatGPT get a clear error, and nothing falls
  back to another provider. Agents, histories and other providers are unaffected. Recovery is
  an adapter update, or an operator choosing another provider. The check repeats whenever the
  program file changes and after each Arogo restart. It cannot notice a change that OpenAI makes
  on its servers without a new program.
- Codex's notes about its own sandbox are turned off, because "only permits reading files" made
  the model decline Arogo's file tools. The sandbox itself is unchanged and still checked. Codex
  may ask its model again within one step; Arogo stops a step after four such requests.
- `cli_process.py` runs the child: allowlisted environment (no API keys reach it), empty
  working folder, bounded output, and a Windows job or Linux process group so that stop,
  timeout and exit end every descendant. `cli_codec.py` writes the conversation and tool list.
- **Safety check.** Each installed program file must first pass `cli_lockdown.py`: a fake model
  on loopback asks it to run commands, write a file, start a sub-agent and open a mentioned
  file; canary `CLAUDE.md` and `AGENTS.md` files must not be loaded. A changed file is checked again; a failure disables the provider.
- **File mentions.** With every tool off, Claude Code still opened `@path` found in message
  text and sent that file's content. Its documented setting now turns this off, the codec also
  escapes `@`, and the safety check contains a canary file.
- **Account.** Arogo uses its own CLI profile outside the repository and database. Claude Code
  signs in and stores the credentials; Arogo reads only the login type and plan name. A
  sign-in that is not a subscription is refused.
- **Consent** reuses the per-agent authorization, bound to the exact profile digest, with no
  price. Each request is recorded before dispatch at zero dollars; stopped requests stay
  counted as unknown usage. Usage is reported as requests and tokens, separate from spending.
- **Limits.** A rejected plan limit holds the provider until its reset time. If paid extra usage
  is reported, that reply is discarded and the provider is held until it resets or the operator
  reconnects. The first such reply cannot be prevented. There is no fallback or automatic retry.
- **Codex differences.** It cannot hide all of its tools, so it gets no execution environment, a
  read-only sandbox and no approvals, and the safety check compares the visible tools with an
  exact reviewed list, for each model. `gpt-5.5` fails it and is refused. `$name` in a message
  loaded that skill's file, so `$` is escaped as well. Its limits are read before each request:
  a reached limit, an unknown limit or purchased credits all stop the request. It has no output
  limit, so Arogo stops a reply that passes 8 bytes per allowed token. That is a safety cutoff, not a token
  count: usage arrives only after a reply, so a cut-off request is recorded with unknown usage and fails as
  `output_limit`, which is never retried. Its model list is Codex's own.
- **UI.** The Providers panel connects accounts and shows the safety check, plan limit and usage.
  Under About, each agent has one provider, model and consent control; it calls the same consent
  and model routes as before. Changing an agent invalidates its consent, and the control asks again.
- ChatGPT is offered by default since onboarding; Claude only where the host sets `AROGO_SUBSCRIPTIONS=claude,codex`. The
  Windows launcher reads it from the untracked `.local/local-settings.cmd`. See
  [provider-plan.md](provider-plan.md) for provider terms and limitations.

## Adaptive learning (operator-approved, 2026-12-26)

A lesson turns one verified reply into a proposed skill. It reuses the engine, receipts, skill
revisions, both approvals and keyword activation. It adds one column, one read-only tool and one
route; the contract is in [learning-plan.md](learning-plan.md).

- **Start.** Only `POST /runs/{id}/learn`, the operator's click. The host requires a succeeded
  specialist run whose verdict is `passed`. `runs.learned_from` links the
  lesson to its source, and a unique index allows one active or succeeded lesson per source. A
  failed, stopped or interrupted lesson can be started again.
- **Evidence.** The lesson request is fixed host text. Everything from the other agent arrives
  through `read_run_evidence`, at most 8 KB, marked untrusted: request, steps, errors, failed
  output and edit excerpts. Contents that were only read, and the output of programs that passed,
  are left out. Any other run is denied, as is any use outside a lesson.
- **Sharing.** If Arogo uses a provider that is not free and local, the click must name it. The
  tool compares that name with the provider the run actually uses, so a change in between sends
  no evidence.
- **Lessons stay out of later context.** This was not in the plan. Arogo's normal consent
  covers its own conversation, not another agent's work, so a lesson read locally must not be
  resent after Arogo moves to Claude. Lesson runs therefore start without earlier messages and are
  never resent. They remain in the visible history; Arogo cannot refer back to them. For the same
  reason `read_catalog` lists a learned skill by ID, revision and status without its description, and
  a search does not match that description. An
  approved skill's text still goes to whichever provider its own agent uses, and to Arogo's
  provider inside a later confirmed lesson from that agent. `read_run_evidence` names only the source
  agent's own skills: learned from it, or assigned to it and not learned from another agent.
- **Rules on the proposal**, enforced by the host and correctable by the model: evidence seen
  first, one skill per lesson, at most 1,500 characters, one to four keywords, assignment only to
  the source agent. Every keyword must appear in the source request: live, the model added
  "module" although told not to, and one general keyword loads a skill everywhere. A keyword must also
  tell the work apart. It is refused if it consists only of general words (`GENERAL` in `skills.py`), or
  if it would load the skill on one of the agent's latest 200 requests whose own tool calls used
  only other workspaces. Workspaces match by name or approved folder; a request that used none proves
  nothing and is ignored. The refusal does not say which rule applied or name the other work, because
  only one run was shared. Ordinary skill proposals keep their rules; the operator reads those keywords.
- **Review.** `GET /skills` derives the source, how many other recent requests would load the
  skill, a diff against the newest approved revision, and per revision how many recent runs
  loaded it and passed their check. These are counts over the latest 200 runs, not proof of cause.
- **Upgrade.** An existing Arogo profile gains only the new tool; edited instructions are kept.
  This changes its profile, so an Arogo on a subscription asks for consent once more.

## Approved handoffs (operator-approved, 2026-12-27)

Arogo proposes one task for one existing agent; the operator approves it; the agent does it in one
ordinary run. The contract is in [handoff-plan.md](handoff-plan.md). It adds one table, two columns
on `runs`, one management tool and four routes, and no second engine or run manager.

- **Nothing waits.** `propose_handoff` stores text and Arogo's run ends, so there is no parent run
  holding a timeout or a lock while another agent works.
- **Approval and start are one transaction.** `Store.start` takes a `claim` that runs inside the
  transaction inserting the run. It compares a digest of the text, the receiver's whole profile, its
  model choice and its workspaces with what the card showed, then marks the handoff approved. A
  refusal, crash or busy agent leaves it pending with no run.
- **Status is derived.** A handoff stores only pending, approved or declined, and when it was accepted.
  Working, failed, stopped and interrupted come from its run, so they cannot disagree.
- **Context stays apart.** Handoff and review runs follow the lesson rule: they start without earlier
  messages and never enter a later context. Files the receiver writes do remain. Memory notes would
  too, and a note has no provider: work approved for a local model could reach Claude in a later chat.
  `memory_put` therefore refuses in handoff, review and lesson runs. Filtering notes by provider when
  they are read was rejected, because a local chat could read one and resend it later.
- **Requested and authorized workspaces are separate.** The task names at most one workspace. That is
  an instruction; the agent's existing grants are unchanged and the card lists all of them. The result
  names any known file changed outside the requested workspace.
- **Results come from receipts.** A passing check counts only if it is current, covers every workspace
  the task or an attempt it revises changed, and those are the workspace the task named, if any. The
  operator can accept any finished result; learning needs a `passed` verdict.
- **A check its own subject changed is flagged, not blocked.** `verification.altered` lists changes to
  files that decide the check by name: tests and fixtures, test setup, a file the command names, or a
  root module that would replace a standard one. Earlier attempts at the same handoff count, as do
  changes a tool does not list. The command still ran and passed, so `passed` stays true; the card and
  the reply say the result is not independent, "Learn from this" refuses it, and skill results do not
  count it. Names cannot prove more: a helper the tests import, or tested code that tampers with the
  test process, is not detected. A baseline of trusted tests would need the operator to maintain one.
- **Review.** Asking for changes starts one Arogo run that reads the result through
  `read_run_evidence`, with the same named confirmation as lessons when Arogo is external. If it leads to
  no live revision, because Arogo proposed none or the operator declined it, the original can be
  accepted or returned again. While a review runs, or its revision is pending or approved, it cannot.
  `Handoffs._open` decides this inside the transaction that starts the review or records acceptance.
  Migration 013 drops the unique index that allowed one succeeded review ever and adds a plain
  index for lookups; `one_running_per_agent` still allows one review at a time.
- **Open work and history.** One query (`TASKS`) derives `settled_at`: null while a handoff is pending,
  running, under review, or finished and undecided. `GET /handoffs` returns every open handoff and the
  50 most recently settled; `?before=<id>` returns the next 50. Failed and stopped tasks are settled,
  because there is nothing to accept, but can still be returned.
- **Decided settings are kept.** Declining stores what was decided on in the same `approved` and `digest`
  columns that approval uses. Declined handoffs from before this show current settings, labelled so.
- **Listing cost.** Listing opened four connections per handoff. It now reads each table once, so the number
  of connections does not grow. SQLite was not the limit.
- **Upgrade.** An existing Arogo gains the tool, and only the exact sentence that ruled out delegation is
  replaced. This changes its profile, so an Arogo on a subscription asks for consent once more.

## Backups (operator-approved, 2026-12-28)

`backup.py` copies the database with SQLite's own backup call, which includes changes still in the write-ahead
log. A copy counts only if its version and row counts match the source and its integrity check passes. It
is written under a partial name and renamed when finished.

- **Before an upgrade**, inside `Store`, so no caller can skip it. If the copy fails, no migration runs and nothing
  is written. A failed upgrade names its copy. Retrying keeps that copy instead of adding identical ones.
- **Daily**, at startup under the instance lock. A failure prints a warning and never stops the start; old
  copies are removed only after a new one succeeds. A server left running for days makes no copy until it restarts.
- **Restore** is a command, not a route, so neither a model nor a browser page can start it. It takes the
  instance lock, checks the chosen file, saves the current database (as raw files if it is damaged), prepares
  the replacement beside it and swaps it in with one rename.
- **Approvals.** An older copy may lack later spending and still hold consent withdrawn since. A restore
  therefore sets the spending limit to $0, deactivates every provider approval and records it. Local tool
  permissions return as they were; the command says so.
- Copies end in `.sqlite3`, which file tools already refuse to open. They are not encrypted, like the database.

## Starting without a provider, and the Windows zip (operator-approved, 2026-12-29)

**Starting.** The model Arogo uses is, in order: the one named with `--model` or `AROGO_OLLAMA_MODEL`; the local
model its saved profile already has; none. With none, its profile says provider `none`, a reserved name nothing
answers to, so every request is refused with `provider_not_chosen` before anything is sent. No schema change and
no second code path: the engine, consent and spending rules are the same. An approved subscription or cloud model
for Arogo is a model preference, as before, and works with a `none` profile. Naming a local model later changes
only the provider and model, and the sentence that repeats them. An enabled provider is never chosen by itself.

**The zip.** `scripts/build_portable.py` packs the official embeddable Python (checksum pinned), the dependencies
at the versions in `requirements-dev.txt`, Arogo and its built interface. Its Python ignores `PYTHONPATH` and the
user's own packages. Three files in `portable/` are for the user: install, start and read me.

- `arogo.install` copies the program to `%LOCALAPPDATA%\Programs\Arogo` and adds a Start menu entry. No administrator
  rights. It takes the instance lock, so it refuses while Arogo runs; refuses a folder that is not Arogo; and swaps
  the new version in only when completely copied, putting the earlier one back on failure.
- Data is in `%LOCALAPPDATA%\Arogo`, where provider sign-ins already were. An update never touches it; the pre-upgrade
  backup runs at the next start. This checkout's launcher and `data/` are unchanged and separate.
- Voice, Ollama and models are not included. The build is not signed, and CI does not upload it.

## Onboarding (operator-approved, 2026-12-29)

One question, "How should Arogo think?", takes the place of the conversation while Arogo has no model. It uses the
existing provider, consent and spending routes; there is no onboarding state, schema change or second engine.

- **Local.** `local_setup.py` asks only the loopback Ollama address, and only when the user looks. A download needs the
  exact model and size the user saw, stops if it grows past that size, and can be cancelled. `POST
  /agents/{id}/local-model` verifies an installed model and changes only the profile's provider and model.
- **Subscription.** ChatGPT is offered, not chosen. Claude stays limited to hosts that enable it. Programs installed
  while Arogo runs are found through the PATH in the registry.
- **API keys.** `credentials.py` is the only place that reads or writes a key. Validation errors no longer repeat
  what was sent, for any route. Offered models: [cloud-inference.md](cloud-inference.md).
- **New agents.** A proposal may name an outside provider that is set up. Where the model names none, the host fills
  in the one Arogo itself uses. The $0 cap stays, and `validate_agent(proposed=True)` skips only the consent that cannot
  exist yet; every request still checks it. The card's tick box makes the ordinary authorization call after adding.
- **A folder.** `POST /agents/{id}/folder` runs the workspace approval and then the exact capability proposal, each
  with its own checks and record. If the second is refused, the first is revoked and a folder just created is removed.
  An approved folder with another mode gets a new identifier, so other agents' access never changes.
- **Programs.** `GET /execution/setup` names the missing part of WSL. Arogo shows the command and never runs it.

## Slow or stalled replies

How long a reply takes does not show whether it is stuck, so silence ends a request, not duration.
Every provider is read as it arrives, through one rule in `streaming.py`:

- Up to 10 minutes until the first words (loading a model, reading a long conversation, thinking), then up to
  5 minutes between pieces. A stalled request ends as `provider_stalled` and is never retried or escalated.
- Connecting and sending keep a 120-second limit. The agent's own time limit still ends the whole run, and
  Stop works at any moment. Received bytes are bounded in proportion to the output tokens allowed.
- **Local:** Ollama sends nothing while it writes a tool call (measured: 12 seconds for 4 KB on a fast GPU), so
  with tools the silence allowed is at least the output limit at 5 tokens a second.
- **Paid:** a reply that does not finish keeps its reserved amount held, as before. Keep-alive events count as
  signs of life because some models think without sending anything else.
- **Claude:** `--include-partial-messages` shows progress only; the finished message is what is used. Claude
  Code's own second, non-streaming request after a broken stream is turned off, because Arogo could not count it.
- **Codex:** already reported progress; its size cutoff is unchanged.

Local models answer one request at a time, because they share one computer. The others wait in order,
and waiting uses none of the run's time limit and is not reported as inference time. The interface does not yet show that a reply
is waiting. Replies are still shown when finished, not word by word.
