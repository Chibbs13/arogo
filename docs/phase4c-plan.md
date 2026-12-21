# Phase 4C: findings and proposed implementation

Planning review on 2026-12-20 at `ee602a0`. The operator approved implementation with
a persistent cumulative budget and per-run caps (both $0), explicit cloud selection,
and separate data-sharing approval. This approval does not authorize credentials or
live paid calls. See [implementation verification](phase4c-verification.md).

## Baseline and verification

The checkout was clean on `main`. Sandbox Git writes and networking prevented fetch;
the operator ran `git pull --ff-only origin main` and confirmed no advance. Local
`HEAD`, `origin/main` and `FETCH_HEAD` subsequently all resolve to `ee602a0`.
Existing CI success was reported by the operator; no new CI run was triggered.

Read AGENTS, the six project development skills, architecture documentation and
the Phase 4A/4B/4B.1 reports. Reviewed the engine, provider protocol, Ollama adapters,
routing, tool/creation/skill authorization, token calibration, migrations 001–007,
usage persistence, startup recovery, API Stop path and frontend model controls.

Actual regressions at this commit:

| Check | Result |
| --- | --- |
| Python, native Windows 3.12 | 199 passed in 7.28s |
| Python, WSL Linux 3.14 | 199 passed in 5.44s |
| Ruff lint and format, both environments | Passed; 51 files formatted |
| Loopback/restart API smoke, both environments | Passed |
| Frontend TypeScript/ESLint and production build | Passed |
| Browser, native Windows Edge | 19 passed in 49.9s |
| Browser, WSL Chromium | 19 passed |

Tests use deterministic providers and isolated state. No live cloud request, API
credential inspection, paid inference or change to the normal database was needed.

## Findings affecting 4C

The shared engine, normalized provider contract, schema-validated tool registry,
explicit approvals, single-process database lock and append-preserving conversation
boundaries are suitable foundations. They do not require replacement. The following
are intentional local-only constraints or extension gaps, not claims of broken local
behavior.

| Boundary | Current implementation | Required change before paid dispatch |
| --- | --- | --- |
| Money | `Limits.max_cost_usd` and `Usage.cost_usd` accept only literal zero; migration 001 enforces zero cost in SQLite | Exact money representation and backward-compatible migration; explicit authorization, not simply removing the free-provider guard |
| Attempts | `Engine._loop` records usage only after `complete()` returns a normalized response | Durable pre-dispatch attempt and reservation; cancelled, disconnected and malformed calls cannot disappear or count as free |
| Concurrency/recovery | One running run per agent; different agents may execute together; recovery marks abandoned runs failed | Atomic application-wide reservations across agents; restart must retain ambiguous dispatched reservations |
| Routing identity | Engine fixes `agent.provider`; preferences and selection identify models by model name; ranking uses local size/memory | Provider-qualified selection and grants; preserve all legacy local modes and restrictions |
| Usage | Two measured token counts; no cache categories, price revision or monetary reservations | Separate token measurements, billing categories, calculated cost, reserved maximum and unknown billing state |
| Calibration | Opt-in full-prompt measurement tied to an Ollama model digest | Keep local behavior; do not assume cloud cache counts or token-count estimates provide the same guarantee |
| Continuation | Message thinking is a string; older-run thinking is omitted | Bounded provider-specific continuation items where required; preserve signed/opaque state and tool IDs without treating it as visible chat |
| Authority | Tools need agent and host grants; creation limits are bounded by Arogo; APIs trust the local operator | Independent, explicit spending and data-egress authorization; master/skill/model selection cannot grant it |

Concrete source locations: [engine](../src/arogo/engine.py),
[models](../src/arogo/models.py), [provider protocol](../src/arogo/providers.py),
[routing](../src/arogo/routing.py), [store](../src/arogo/store.py),
[initial schema](../src/arogo/migrations/001_initial.sql),
[API](../src/arogo/api.py) and [model UI](../frontend/src/ModelDetails.tsx).

In particular, a post-response token-overrun check cannot undo a cloud charge.
An SDK retry, malformed response or cancelled request must not escape the spending
ledger. Stop correctly cancels the local task today; that does not establish remote
billing cancellation. Actual client-disconnect transport behavior also needs a
focused integration test rather than assuming a browser disconnect cancels ASGI work.

## Recommended scope and invariants

- Keep one engine, registry, SQLite database and conversation context builder.
  Add two adapters, not agent frameworks or provider-specific execution loops.
- Default provider remains local. Paid providers, paid automatic selection and
  all spending caps default to disabled/zero. Keys alone grant nothing. Disabled
  providers make no discovery, counting or inference requests.
- Start with text and existing client-executed function tools. Exclude provider
  web search, hosted tools, files, audio, background jobs and new service tiers.
  Speech stays local irrespective of inference configuration.
- Use exact USD accounting: integer fixed units in SQLite and calculations, with
  Decimal/string conversion at API boundaries. Keep one authoritative monetary
  value, not competing floating-dollar and integer totals. Preserve legacy zero
  values and all existing usage/calibration rows when migrating the zero-only schema.
- Require an explicit application budget, target-agent run cap, provider/model
  authorization and consent to send the applicable history, instructions, activated
  skills and tool results off-device. Operator approval is separate from storing a
  model preference. No master tool can enable a provider, raise a budget or approve
  its own request. Keep `agents.config` authoritative for agent execution limits;
  authorized cap changes and their approval records must commit atomically.
- Recommend a persistent cumulative application budget plus per-run caps initially.
  No automatic calendar reset, borrowing or reset when a conversation changes.
  New databases start at zero. Revocation blocks subsequent requests; it cannot
  undo already dispatched work.

### Spending state machine

For every paid model attempt, before inference:

1. Validate the current authorization and provider/model capability/price revision.
2. Compute a defensible input bound and actual requested output ceiling. Reserve
   their worst-case billable cost in a short `BEGIN IMMEDIATE` transaction, checking
   both the run cap and the shared application cap.
3. Persist a unique attempt ID and dispatch state before sending. Do not hold a
   database transaction across network I/O. Disable transport/SDK inference retries.
4. Persist valid reported usage even when the answer is refused, incomplete or its
   tools fail validation. Calculate charges centrally from the approved price
   snapshot; reconcile the reservation exactly once before another request.
5. If dispatch may have occurred but usage is unavailable, mark it indeterminate
   and retain its worst-case reservation, including token exposure. Never refund
   it merely because the local task was cancelled or the app restarted. Release a
   reservation only with evidence of non-dispatch/non-billing, or settle it from
   valid usage. Explicit operator reconciliation must be audited, not silently
   erase a possibly billable request.

The application invariant is `settled cost + outstanding reservations <= approved
application cap`, with the same check at run scope. SQLite must serialize admission
of concurrent agents and make settlement idempotent. Crash or cleanup failure keeps
the conservative hold. Unknown rates are not zero. Local runs remain available when
paid funds are exhausted or uncertain.

Do not base a hard USD guarantee on the learned Ollama estimate, a typical cache
hit, a character/token ratio or an arbitrary safety percentage. OpenAI documents an
exact input-count endpoint; Anthropic describes its count as an estimate. Decide
and test the selected models' upper-bound contract before enabling them. Where a
tighter safe bound is unavailable, a verified worst-case context/rate ceiling can
be used; it may reject small budgets. If no defensible ceiling exists, refuse the
paid call. Counting APIs themselves need prior egress authorization and verified
billing terms; do not call them for every routing candidate.

Versioned prices must cover the selected context tier, input/cache categories,
output including reasoning, and any allowed surcharge. Disable unsupported pricing
features and reject stale/unknown price configurations. This enforces an Arogo
dispatch/ledger limit under approved provider price ceilings, not a guarantee about
other applications' spending or the provider's entire account invoice. Missing
usage and external billing uncertainty must remain visible.

### Deterministic routing

Preserve Profile, explicit selection and Automatic (local) exactly for old profiles.
Add provider identity to explicit choices, restrictions and run records without
rewriting stored agent identities. Empty legacy `allowed_models` must never become
permission to use every cloud model.

Paid Automatic is deferred by the operator's decision. Only explicit provider/model
selection is implemented. Existing local difficulty heuristics remain explainable
signals, not proof of answer quality. No routing inference call.

Select the provider once per run. Keep bounded local escalation and completed-tool
non-replay. Initially prohibit mid-run cross-provider switching and automatic paid
retries/escalation: continuation state differs and previous attempts may be billed.
An explicit cloud selection must fail visibly when unavailable or unaffordable,
never silently substitute another provider or increase spending.

## Small implementation steps, after plan approval

1. **Finance and compatibility first.** Add the exact money types, minimal additive
   authorization/budget/attempt ledger and migration beyond schema 7. Rebuild the
   old constrained usage table only if necessary; preserve IDs, timestamps, prompt
   calibration and all history. Prove zero-default/no-egress, concurrent admission,
   duplicate settlement, crash recovery and indeterminate holds using fake providers.
2. **Qualified model identity and operator consent.** Extend the existing model
   preference/routing/API flow and immutable approval patterns. Reuse existing
   transactional profile-update patterns; do not add a general profile-editing
   framework. New grants do not broaden tools or skills. Recheck authorization
   before every paid step, and preserve all local behavior with no paid grant.
3. **OpenAI adapter.** Prefer the Responses API over the existing HTTPX2 transport;
   use official HTTPS, server-only credentials, no redirects, bounded payloads,
   explicit token ceilings, non-streaming execution and `store=false`. Map function
   calls/results through the existing registry and retain required opaque reasoning
   items. Start from verified allowlisted model IDs/capabilities, not presumed account
   access. Test error/usage/continuation fixtures without live inference.
4. **Anthropic adapter.** Use the first-party Messages API and the same engine/ledger.
   Pin a verified API version and supported authentication. Normalize content blocks,
   tool-use IDs/results, stop reasons, cache categories and required thinking
   signatures/state. Reject unsupported model/feature combinations. Do not flatten
   signed thinking into the existing Ollama text field.
5. **Small UI extension.** Extend About/model selection and run details with provider,
   exact approval scope, cap/remaining funds and measured versus reserved/unknown cost.
   Keep secrets out of browser state and responses. Existing Stop/New conversation
   controls remain; show potential outstanding charges without claiming a refund.
6. **Verify and review.** Run all existing suites on Windows/Linux, preservation
   migrations, mocked provider contracts and real-browser consent/budget/Stop tests.
   Only after a separate explicit credential-and-spend authorization perform one
   bounded live conversation and allowed tool round trip per provider with isolated
   data. Otherwise report live integration as unverified. No paid test in CI.

No new SDK is presently required: HTTPX2 and the existing interface cover the narrow
scope. Add a dependency only if a concrete verified contract cannot be implemented
reliably with them. Do not introduce another database, queue, scheduler or agent loop.

## Required acceptance cases

- At zero budget, disabled provider or absent grant: no cloud HTTP call, including
  metadata/counting, even if credentials are present or chat/skills demand it.
- Approved explicit OpenAI and Anthropic selections use the same engine, tools and
  persisted independent conversations. Provider name collisions cannot misroute.
- Simultaneous agents cannot overdraw; equality at a cap, fractional rates, invalid
  money, token overruns, cache categories and duplicate provider responses are tested.
- Usage/cost is retained for incomplete answers and denied tools. Timeouts, Stop,
  malformed responses, disconnects and process restart preserve uncertain exposure;
  no implicit request/tool replay or zero-cost fiction.
- New conversation, provider preference changes and restart never reset spending.
  Legacy local escalation, skill approvals, speech, cancellation and calibration pass.
- UI cannot bypass server grants or caps, increase a cap by selecting a model, leak
  keys or imply `store=false` means zero provider retention.

## Provider documentation checked

Current official documentation was consulted for planning. Model availability,
pricing and chosen-version wire details must be rechecked during implementation;
no API account access or consumer subscription entitlement has been assumed.

- [OpenAI quickstart/authentication](https://developers.openai.com/api/docs/quickstart),
  [function calling/schema behavior](https://developers.openai.com/api/docs/guides/function-calling),
  [reasoning and stateless continuation](https://developers.openai.com/api/docs/guides/reasoning),
  [token counting](https://developers.openai.com/api/docs/guides/token-counting),
  [pricing](https://developers.openai.com/api/docs/pricing) and
  [data controls](https://developers.openai.com/api/docs/guides/your-data).
- [Anthropic API/authentication](https://platform.claude.com/docs/en/api/overview),
  [Messages contract](https://platform.claude.com/docs/en/api/messages/create),
  [token counting](https://platform.claude.com/docs/en/build-with-claude/token-counting),
  [prompt caching](https://platform.claude.com/docs/en/build-with-claude/prompt-caching),
  [thinking continuation](https://platform.claude.com/docs/en/build-with-claude/thinking)
  and [pricing](https://platform.claude.com/docs/en/about-claude/pricing).

The approved decisions are cumulative-plus-run budgets, explicit cloud selection
only, local defaults, separate context consent and atomic durable exposure. No
positive budget, credential provisioning or live paid test is authorized for this
development session.
