# Provider integration: audit and proposed plan

Status: proposal, not implemented. Needs operator approval. Official documentation read
2026-12-23; no account was used and no cloud request was made.

## What providers officially allow

| Option | Status | Basis |
|---|---|---|
| Local (Ollama) | Supported, default | existing |
| OpenAI API key | Supported | existing adapter, never run live |
| Claude API key | Supported | existing adapter, never run live |
| ChatGPT plan sign-in | Supported, in preview, for open-source and locally hosted apps | [Sign in with ChatGPT: plan usage](https://developers.openai.com/siwc/token-sharing-open-source) |
| Claude plan sign-in | **Not permitted** for third-party apps without Anthropic's prior approval | [Legal and compliance](https://code.claude.com/docs/en/legal-and-compliance), [Agent SDK](https://code.claude.com/docs/en/agent-sdk/overview) |
| Claude plan credits through an API key | Max, Ultra and Team only | [API credits for subscribers](https://platform.claude.com/docs/en/about-claude/api-credits-for-subscribers) |

Claude: developers may not offer Claude.ai login, route requests through plan credentials,
or collect or store those credentials. A user may sign in to the unmodified Claude Code
program, but that runs its own agent loop and tools, bypassing Arogo's gateway and receipts.
Arogo will not do either. Instead a subscriber links a Claude Console organization to the
plan, receives monthly credits there ($100 Max, $200 Ultra, Team pooled up to $500; none
for Pro or Enterprise) and gives Arogo an ordinary API key from it. Arogo needs no special
code for this. Without other credits or auto-reload, requests stop when credits run out.

ChatGPT: a browser sign-in with PKCE issues tokens that work on the public
`https://api.openai.com/v1/responses`. Codex app-server is also documented but brings its
own agent loop, so it is not used. Limits that affect Arogo:

- Preview; eligibility depends on account, workspace and region.
- Usage is shared with the user's other ChatGPT-plan apps and may use purchased credits if
  the user allows that in ChatGPT settings. Arogo sees tokens, not dollars, so it cannot
  promise $0. The per-app limit and the credits switch are in ChatGPT → Settings → Usage.
- `max_output_tokens` is rejected. Arogo must stop reading at its own limit; that does not
  prove generation stopped or was not counted.
- Streaming is required and function tools must be grouped in a namespace.
- The documented model fields give names, not context sizes. Unless the live catalog
  reports them, Arogo uses one conservative window.
- Paid or remotely hosted versions of Arogo would need a separate OpenAI agreement.

## Audit of the current architecture

Reuse unchanged: the `Provider` contract, one engine loop, the tool gateway, per-agent
`ModelPreference`, context-sharing consent bound to the exact profile, spending
reservations, and stop-without-fallback on failure. Provider and model are already chosen
per agent, Arogo included.

Gaps:

1. The cloud adapters have only run against mocked transports.
2. Cloud setup needs a hand-written JSON price file. The UI shows nothing until it exists.
3. Selection is split: authorize under About, then choose under Model.
4. Provider names are fixed to `openai` and `anthropic` in the models, UI and one database
   constraint.
5. Authorization assumes dollars. Plan usage needs the same consent without a price.
6. The adapter reads whole responses; ChatGPT plan usage requires streams.

## Plan

**1. API keys, live and usable from the UI.** Ship a small reviewed price list (same schema
and expiry as today; `AROGO_CLOUD_MODELS_PATH` still overrides it). Keys stay in environment
variables. Replace the split selection with one provider → model control per agent that asks
for consent and spending limits in place when required. Fix only what live calls prove wrong.

**2. ChatGPT plan.** Provider ID `chatgpt`, reusing the OpenAI message conversion.
Sign-in, refresh and sign-out in one small module; a temporary `127.0.0.1` listener receives
the callback, so Arogo's cross-site protection is unchanged. The ID token is verified with
PyJWT, already installed through `mcp`. One account at first. Tokens live in one owner-only
file outside the repository and database, never in the UI, logs, prompts or tool output.
Same per-agent consent; no dollar reservation; the UI says "Using ChatGPT plan", never "$0".
One migration widens the authorization constraint.

**3. Live validation**, then merge approval. Adaptive learning starts only after this.

Not planned: automatic selection of cloud models, fallback between providers, a plugin
system for providers, API keys stored by Arogo, multiple ChatGPT accounts.

This narrowly reopens frozen billing code: consent without a price, for `chatgpt` only.
Reservations, budgets and uncertain charges for API keys are unchanged.

## Invariants

- Local stays the default. New agents start local; only the operator changes a provider.
- Selecting a provider never grants tools, skills or permissions.
- No cloud request without that agent's current consent. Failure or a usage limit stops the
  run visibly; it never switches provider or billing path.
- Tokens go only to OpenAI's documented endpoints; redirects and proxies stay disabled.

## Acceptance

Offline: forged or replayed callback, wrong issuer/audience/nonce, declined plan scope,
refresh rotation and concurrent refresh, revoked session, usage limit, truncated stream,
cancellation, restart, migration of a copied real database, secrets absent from the
database, logs and API.

Live, for each cloud provider with an available account: chat, a tool call, agent creation
from Arogo, and the engineering demonstration, with the number of attempts set beforehand.
Then Arogo on one provider with a specialist on another; switching back to local; revoking.
The local path is rerun to show no regression. Unavailable accounts are reported untested.
