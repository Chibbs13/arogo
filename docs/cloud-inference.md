# Optional cloud inference

Local inference remains the default for existing and new agents. OpenAI Responses
and Anthropic Messages use the same engine and tool registry. No cloud discovery,
token-counting call, retry, fallback or paid automatic routing runs in the background.
No credentials were provisioned and no live cloud calls were made to verify this phase.

## Setup inside Arogo (Windows)

Choose **An API key** on the first screen or **Providers → API keys**. The key goes to Windows Credential Manager
under your account (`Arogo/<provider>-api-key`) and nowhere else: not the database, backups, logs, files or the page.
If Credential Manager is unavailable the key is refused. A key in the environment is not used by itself, because
other programs set the same variables. Removing a key withdraws every approval for that provider.

The models offered are in `src/arogo/cloud_models.json`: official standard prices read on 2026-12-29, for prompts
under the providers' long-prompt thresholds, expiring on 2027-04-01. After that date they are refused until an update
reviews them. A key is not tested when saved; its first use is the first real request. No live request was made
to verify this. If a long reply has to drop its oldest messages midway, Claude models can reject the next step
because their earlier thinking no longer matches; the reply then fails visibly and nothing is retried.

## Host configuration

This still works and takes precedence, provider by provider.

Only configure this after separately authorizing an API account and paid use.
Consumer subscriptions do not establish API access. Keep keys and personal model
configuration outside Git. Arogo does not load `.env` files.

1. Verify the account's exact model ID, text/function-tool support, context ceiling,
   output ceiling and standard-tier USD prices using official documentation and your
   account's terms. Prefer pinned model IDs: a response with a different model ID
   is rejected and its exposure retained. Aliases returning another ID are unsupported.
2. Write a JSON array of model declarations in an ignored file such as
   `.local/cloud-models.json`. Every category rate is a ceiling in USD per million
   tokens, including the highest applicable long-context tier. Replace **all**
   placeholders below; this template deliberately fails validation unchanged:

   ```json
   [{
     "provider": "openai",
     "model": "REPLACE_WITH_VERIFIED_MODEL_ID",
     "context_tokens": 0,
     "max_output_tokens": 0,
     "tools": true,
     "price_revision": "REPLACE_WITH_REVIEW_DATE_AND_SOURCE",
     "valid_until": "REPLACE_WITH_UTC_PRICE_EXPIRY",
     "rates": {
       "input": "REPLACE_WITH_CEILING",
       "output": "REPLACE_WITH_CEILING",
       "cache_read": "REPLACE_WITH_CEILING",
       "cache_write_5m": "REPLACE_WITH_CEILING",
       "cache_write_1h": "REPLACE_WITH_CEILING",
       "cache_write_30m": "REPLACE_WITH_CEILING"
     }
   }]
   ```

   For Anthropic use `"provider": "anthropic"` and `"api_version": "2026-10-21"`
   (the version reviewed for this implementation). Do not enable models requiring
   unsupported request parameters. The adapter supports standard-tier text and
   client-executed function tools only. OpenAI's implicit 30-minute cache writes
   are included in pricing/usage; explicit caching and 12-hour writes are unsupported.
   It never requests hosted
   tools, files, audio, fast/priority tiers or background work. Cache categories must
   still have explicit ceilings; do not treat an unknown rate as zero. Use zero only
   for a category verified not to incur charges for the selected configuration.
3. Set `AROGO_CLOUD_MODELS_PATH` to that file and supply `OPENAI_API_KEY` and/or
   `ANTHROPIC_API_KEY` in the server process environment. Organization-scoped
   Anthropic keys also need `ANTHROPIC_WORKSPACE_ID`. Only these first-party API-key
   flows are supported; consumer sign-in, OAuth, Azure, Bedrock and Vertex are not.
   Credentials remain server-side and are never saved to SQLite or sent to the UI.
4. Launch normally, e.g. `.\scripts\start-windows.cmd` on the existing Windows
   installation. No change to the normal database path or local model is needed.
   Enabling a configured adapter sends no cloud HTTP request. Invalid configuration
   appears under About while local text chat remains available.

Fixed HTTPS destinations, TLS verification, disabled redirects/proxies and no
automatic HTTP retries prevent hidden alternate inference paths. Configuration
declares capabilities; it does **not** prove account access or live interoperability.
The provider may reject a model, API version, tools or parameters at first use.

## Operator approval and selection

Open **About → Cloud inference** for the target agent. Inspect the current cumulative
budget, metered cost and held exposure. Enter an exact USD amount and press
**Approve cumulative budget**. This is a lifetime application cap, not a monthly
allowance or an amount added to the previous cap. It cannot be lowered below total
exposure. Concurrent budget changes require reloading the latest policy revision.

Choose a cloud provider/model, inspect its reviewed prices and the exact agent
configuration, enter a per-run cap, and explicitly check the context-sharing consent
before **Authorize cloud use**. That consent covers the agent's applicable history,
instructions, assigned skills, tool schemas and tool results, including future turns
until revoked. Previously completed local conversations may therefore be included.
Use **New conversation** first if old context must stay local; old history is retained.
The approval is bound to the profile, skill content, tool schemas, model and price
configuration. Changes require fresh consent. No additional tool rights are granted.

Authorization leaves the current model unchanged. Choose the approved provider/model
under **Model** to use it. **Profile model** and **Automatic (local)** retain local
behavior. Cloud failures stop visibly; nothing retries or silently changes providers.
Revoke blocks subsequent cloud requests, including a tool-result continuation.
It cannot undo a dispatched request. Switching to local remains possible when funds
are held or exhausted. New agents always start with a $0 run cap. One proposed on an outside
provider can send nothing until you approve it, on its proposal or later.

The loopback/same-origin API has the application's existing same-user trust boundary,
not authentication or protection against a malicious process running as that user.
Do not expose it to a network. Chat text, skills and model output cannot call the
operator approval endpoints or change spending.

## Spending semantics and limitations

Money uses integer billionths of a dollar in SQLite, exact decimal strings at API
boundaries, and conservative rounding upward per request. JSON integer zero remains
compatible with existing profiles. Positive amounts must be strings, not floats.

Before every cloud request, a short `BEGIN IMMEDIATE` transaction checks authorization
and reserves the **entire configured model input context** at the highest input/cache
rate, plus the actual requested output limit at the output rate. Both the application's
cumulative exposure and this run's exposure must fit their approved caps. The
reservation uses that worst-case financial bound, independently of prompt-fit token
estimates. It can require considerably more budget than the eventual reply costs.

The dispatch marker commits before HTTP. Valid returned usage settles at the approved
price snapshot, including cached input, cache creation and output/reasoning without
double-counting. Unused reservation is released. Valid usage survives invalid answers,
denied tools and output-limit errors. Measured tokens and calculated cost are persisted
together with settlement. A provider exceeding its bounds suspends further cloud use.
The cost shown is calculated using approved price ceilings, not an imported invoice.
OpenAI must report `input_tokens_details.cache_write_tokens`, including zero when
no writes occurred. Older/other models omitting that field are not supported for
settlement: their calls fail with uncertain billing rather than assume zero writes.

Cancellation, timeout, HTTP errors, unknown billing features, oversized/malformed
responses, missing usage, mismatched model IDs and interrupted dispatch keep the full
reservation as uncertain. Restart changes sent attempts to uncertain and never replays
them. An un-dispatched reserved attempt can be released on recovery. **Stopping a reply
does not establish a refund.** Starting a conversation, changing models or restarting
never resets usage, caps or holds. A client disappearing also does not prove that the
remote request stopped; it may still complete and settle normally.

There is deliberately no automated invoice reconciliation, hold expiry/refund or
suspension reset in this phase. Uncertain exposure can permanently consume the original
budget; the operator can explicitly approve a larger cumulative cap while keeping that
exposure counted. Do not edit away holds or delete the database to reset spending.
Rates and capabilities are reviewed host declarations; expiry blocks stale declarations,
but Arogo cannot guarantee a provider's invoice if the provider changes/breaks its
contract. The caps cover this Arogo database, not taxes, other clients or accounts.

`GET /spending` returns the policy, totals and authorizations; `GET /runs/{id}` includes
metered calls and reserved/settled/uncertain attempts. SQLite retains price snapshots
and immutable approval decisions. No normal startup migration was run against personal
data during verification; synthetic schema-7 migration tests cover preservation.

## Official protocol references

Reviewed 2026-12-20; no account availability is inferred from these pages.

- [OpenAI authentication](https://developers.openai.com/api/docs/quickstart),
  [function tools](https://developers.openai.com/api/docs/guides/function-calling),
  [reasoning continuation](https://developers.openai.com/api/docs/guides/reasoning)
  and [pricing](https://developers.openai.com/api/docs/pricing).
- [Anthropic authentication/version headers](https://platform.claude.com/docs/en/api/overview),
  [Messages, tools and usage](https://platform.claude.com/docs/en/api/messages/create)
  and [pricing](https://platform.claude.com/docs/en/about-claude/pricing).

`store=false` on OpenAI requests is not a promise of zero provider retention. Review
the provider's own data policy before approving any transmission.
