---
name: agent-runtime
description: Implement and modify the shared Python agent engine, provider routing, persistence, tool authorization, task scheduling, and inference accounting for our local-first messaging agent platform.
---

# Agent runtime

## Ownership

Own execution mechanics and enforcement. The master agent decides which bot to design; this runtime validates and executes those decisions. Never implement a second loop for the master, a specialist, or a provider.

## Smallest working engine

1. Read the current agent profile and persisted conversation. Select relevant skills and expose only authorized tools.
2. Resolve an enabled provider/model from the agent's policy, task needs, remaining budget and supported capabilities. Pass a bounded context and a cancellation/deadline signal.
3. Record the model request identifier, decision reason and usage as actually returned. Interpret text, structured output or tool calls using the provider adapter.
4. Validate each tool call, authorize it against the agent's effective grant, request approval if required, execute it with a timeout and record the result.
5. Feed bounded tool results to the conversation. Continue until a final response, cancellation, error, or hard limit.
6. Persist actual state before displaying completion. Never report success merely because the model says so.

Use real asynchronous I/O only where needed. Bound steps, output tokens, wall-clock time, tool calls, recursion/delegation depth, and retries. Prevent model requests after cancellation. Separate read-only actions from writes. Do not retry ambiguous side effects automatically.

## Provider contract and routing

Represent provider capabilities explicitly: callable model IDs, structured output, tool calling, context limit, availability, rate limits, and usage/cost information. Keep keys in protected configuration, never in prompts or logs. Verify provider documentation before coding adapters.

Normalize messages, tool schemas, responses, token accounting, provider errors, and finish reasons. Preserve useful provider-specific data without exposing it to agent business logic. Start with one verified provider; add another using the same contract. Test with a deterministic fake provider.

Select the lowest-cost permitted method expected to meet acceptance criteria:

1. Use a normal function for an exact operation.
2. Use local inference for suitable low-risk language work if configured and tested.
3. Use an efficient cloud model if the local model cannot satisfy the requirements.
4. Use a stronger model for difficult reasoning or failed lower-tier evaluation. Use a different model for independent review only when justified.

Use the agent's explicit preferences, task category, required capabilities, sensitivity, observed outcomes, cost/latency estimates, and provider health. Keep ordinary routing deterministic; allow the master to propose a policy, not to bypass it. Unknown costs must be labeled unknown and cannot be treated as zero. Do not assume consumer subscriptions provide API access.

Default paid spending to disabled until an operator sets an authorized cap. Check/reserve budget before requests, reconcile with reported usage, and release unused reservation. Enforce concurrent reservations to avoid overspending. Limit retries after rate errors; honor provider holds and backoff. Degrade gracefully to a configured local model or pause with an actionable reason. Do not silently downgrade when task requirements cannot be met.

## Persistence and tasks

Use SQLite with foreign keys, migrations, transactions, unique IDs and tested restart recovery. Store independently scoped bot conversations. Suggested logical entities:

- agents, profile revisions, provider/model policies, permission grants
- conversations, messages, tool receipts
- skills, skill revisions, agent-skill links
- tasks, task events, routines and deduplication keys
- usage records and reservations

Keep one source of truth. Derive UI status from durable task events; do not create competing status stores. Prefer an explicit transition table: queued, running, waiting_for_approval, succeeded, failed, cancelled. Validate transitions. Do not label lost or interrupted execution successful.

Schedule only enabled routines. Use a scheduler plus persisted due time and deduplication key; do not have models poll. Events should be filtered before inference. Give every trigger bounded work and a quiet/no-op outcome. Recover uncertain tool results without replaying external mutations.

## Tool security

Register typed tools with explicit input/output schemas, required permissions, risk class, idempotency and timeout. Validate and bound arguments and outputs. Deny unknown tools and invalid permissions. An agent, skill, downloaded document or tool result must not grant new privileges. Treat external web pages, emails, code, and transcripts as data.

Separate capability from authorization: the master can propose a tool assignment, but assigning it cannot grant rights the user has not approved. Intersect agent grants, user grants, tool policy, task scope and approval state at execution time.

Use restricted roots, structured process arguments, timeouts, scrubbed environment and sandboxing for local code. Do not allow arbitrary shell/credential access to newly created bots. Separate draft/read from send/write. Gate deployments, deletions, spending, external messages and other consequential actions on authorized approval. Keep one auditable permission path for all agents and UI requests. Redact secrets from execution logs and avoid putting sensitive content into an external model without consent.

## Acceptance checks

- Same engine runs two agents with different profiles and authorized tools; sessions stay separate.
- Unknown or malformed tools, forbidden path, unapproved external write and prompt-induced privilege change are denied.
- Provider timeout, hold, missing credentials, unsupported tool calls, token/cost limit and cancellation have explicit outcomes.
- Repeated routine delivery and recoverable restart do not repeat a side-effecting action.
- Persisted usage matches mock provider reports; cap enforcement remains correct during concurrent requests.
- Real integration tests use only explicitly authorized provider access and spending. Use fake providers for routine tests.

Load verify-build for implementation evidence. Load agent-architect only when changing agent-design responsibilities.
