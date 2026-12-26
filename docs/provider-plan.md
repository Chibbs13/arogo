# Provider integration: audit and proposed plan (revision 2)

Status: approved 2026-12-23. Milestones 1 to 3 are implemented; Codex is partly validated live
([providers-verification.md](providers-verification.md)). Both programs now list tools natively
instead of using the schema reply described below (see architecture.md). Audit 2026-12-23 with Codex
CLI 0.179.0 and Claude Code 2.1.357 on Windows. No model turn was run on a subscription.

Direction (operator, 2026-12-23): subscriptions run through the official, unmodified Codex
and Claude Code programs. Direct ChatGPT sign-in is deferred, not abandoned; see the end.

## 1. Architecture

| Category | Provider ID | Transport | Money |
|---|---|---|---|
| Local | `ollama` | existing | none |
| Subscription | `codex` | `codex app-server` over stdio | plan allowance |
| Subscription | `claude` | `claude -p`, JSON stream | plan allowance |
| Cloud API | `openai`, `anthropic` | existing HTTPS adapter | reserved dollars, $0 today |

**The CLI is a model, not an agent.** One engine step is one `Provider.complete()` call. The
adapter sends the agent's instructions, conversation and tool schemas, with the CLI's own
tools disabled. The reply must match one fixed schema:

```json
{"content": "text", "tool_calls": [{"name": "file_read", "arguments": "{\"path\":\"a\"}"}]}
```

`arguments` is a JSON string, as in OpenAI's own function calls. Arogo parses it strictly and
turns it into the existing `ToolCall`. The existing engine then checks grants, runs the tool
through the gateway, writes the receipt and starts the next step. Malformed replies are
refused, never repaired. There is no second agent loop, history, memory or permission path.

Alternative not chosen: give the CLI Arogo's tools through MCP or Codex `dynamicTools` and let
it loop. Tool calls would be native, but the CLI would decide steps, context and stopping.
If schema replies prove unreliable, Codex `dynamicTools` is the fallback to evaluate: calls
do return to the host (tested), but the interface is marked experimental.

Shared code is limited to what both adapters need: one bounded child-process runner and one
conversation/reply codec. Everything else is provider-specific.

## 2. Axiom components

The referenced public repository contains only the mathematics research. The subscription
code was found in the operator's local Axiom orchestrator checkout and read there. Nothing
was copied; Arogo gains no dependency on it.

| Axiom pattern | Decision |
|---|---|
| Model turns with structured replies; the orchestrator acts | Reuse the design |
| Minimal app-server client: bounded queue, deadline, stop check | Reuse, on Arogo's async runtime |
| Bounded output, wall-clock limit, partial output kept for diagnosis | Reuse |
| Login check before dispatch; API-key logins refused | Reuse |
| Read plan windows first; refuse when paid credits are active | Reuse |
| Parse rate-limit events and reset times into a provider hold | Reuse, without automatic resume |
| Compare the model reported with the model requested | Reuse |
| Codex feature flags for disabling tools | **Insufficient on 0.179.0**: sub-agents, patching and image viewing remained |
| Detecting forbidden tools from events | Insufficient alone: refused Codex attempts emitted no event |
| Repairing trailing commas and code fences | Not adopted; Arogo stays strict |
| Docker workers with login volumes | Not adopted; Linux-only and heavy. No CLI tool runs here |
| Fixed role-to-provider mapping, fallback, scheduler, supervisor, campaigns | Not adopted |

## 3. Capability comparison

"Tested" means run against a fake model server on this computer with an empty profile and a
dummy key. "Documented" means read, not run.

| | Ollama | Codex CLI | Claude Code CLI | Cloud APIs |
|---|---|---|---|---|
| Tool calls | native | schema reply | schema reply | native |
| Structured output | not used | `outputSchema`, accepted (tested); live unverified | `--json-schema`, one request (tested) | native tools |
| CLI's own tools | n/a | cannot all be hidden; effects blocked (tested) | none offered (tested) | none requested |
| Model requests per Arogo step | 1 | usually 1; not capped | 1 with `--max-turns 1` (tested) | 1 |
| Output limit | enforced | **not enforced**; Arogo interrupts | enforced by environment setting (tested) | enforced |
| Model list | dynamic | dynamic, `model/list` (tested) | **no CLI listing**; documented aliases | reviewed file |
| Context size | known | reported after a turn | not reported | reviewed file |
| Usage limits before a run | n/a | `account/rateLimits/read` (tested) | **none documented**; known from replies | n/a |
| Login status | n/a | `account/read` (tested) | `claude auth status` (tested) | key present |
| Sign-in from the UI | n/a | returns a browser link (documented) | `claude auth login` opens the browser (documented) | environment variable |
| MCP, sessions | n/a | available, unused | available, unused | unused |

Lockdown results, using a scripted hostile model:

- **Claude Code** with `--safe-mode --strict-mcp-config --tools "" --permission-mode dontAsk`:
  no tools offered; attempted `Bash` and `Write` calls refused; no file written.
- **Codex** with `environments: []`, `agents.enabled=false`, read-only sandbox, approvals
  `never`, and shell, image, plugin, app, web and hook features off: a JavaScript `exec` tool
  with `apply_patch` remains visible. Patch, shell and sub-agent attempts were all refused; no
  file written. Without `agents.enabled=false`, sub-agent tools stayed available.

## 4. Security and permissions

1. **Authority is unchanged.** CLI text can only become a tool *request*, checked by the same
   gateway. Selecting a provider grants nothing.
2. **Separate profiles.** Arogo sets `CODEX_HOME` and `CLAUDE_CONFIG_DIR` to its own folders in
   the user's application-data directory. Personal logins, settings, MCP servers, skills and
   project files are not loaded (both confirmed as separate logins), so the operator signs in
   once more for Arogo, and disconnecting does not sign out their own CLI.
3. **Credentials stay with the CLI**, which writes them in that folder. Arogo never reads,
   copies or logs them, and removes API-key variables from the child so a key cannot turn
   subscription use into API spending. A login that is not a subscription login is refused.
4. **Lockdown check.** Flags change between versions, so each CLI version must pass the
   hostile-model test above, offline and without quota, before its provider is enabled. A
   failed or missing check disables that provider, like the sandbox isolation check today.
5. **Every process** runs in an empty temporary folder with bounded output and time.
   Stop, timeout and shutdown end the whole process tree on Windows and Linux.
6. **Consent** per agent, bound to its exact configuration as for cloud today: history,
   instructions, skills and tool results go to that provider. Claude Code also adds operating
   system, shell and working-folder details that Arogo cannot remove.
7. **Paid credits.** Codex reports credits first: Arogo refuses while any are available.
   Claude reports paid extra usage only in a reply, so the first such request cannot be
   prevented; Arogo then stops and holds the provider. Operators should keep it switched off
   in their Claude settings.
8. **No fallback** between providers, models or billing paths. A model other than the one
   requested stops the run.

## 5. Provider terms (read 2026-12-23)

- **Codex:** OpenAI's [app-server page](https://learn.chatgpt.com/docs/app-server) allows its
  login for local or open-source applications, recommends moving to Sign in with ChatGPT, and
  never permits it for commercial or hosted services.
- **Claude:** Anthropic's [legal page](https://code.claude.com/docs/en/legal-and-compliance)
  allows a user to sign in to the unmodified program with their own subscription. The same page
  forbids third-party developers from offering Claude.ai login or routing requests through plan
  credentials for their users, and running Claude Code inside a product requires the Commercial
  Terms. It does not say which rule covers a local app that starts the user's own copy.

Proposed handling: Claude support is off by default, uses only a copy the operator installed,
and is for the operator's own use. **It is not advertised or released to other Arogo users
until Anthropic confirms it is allowed.** Arogo never bundles or modifies either program.

## 6. Code changes

| Area | Change |
|---|---|
| New `cli_process.py` | child runner: JSON lines, limits, cancellation, process-tree stop |
| New `cli_codec.py` | conversation to prompt; strict reply to `ProviderResponse` |
| New `codex_cli.py`, `claude_cli.py` | `Provider`, status, models, connect and disconnect |
| New `cli_lockdown.py` | the per-version hostile-model check |
| `billing.py`, `engine.py` | a `subscription` cost class: consent required, no dollar reservation |
| `models.py`, one migration | allow the two provider IDs; existing rows unchanged |
| `api.py` | provider status, connect, disconnect; register the adapters |
| UI | Providers panel; one provider and model choice per agent, consent in place |

Unchanged: engine loop, gateway, permissions, memory, skills, workspaces, Ollama adapter,
cloud adapter and spending ledger. New agents still start on the local model. No new
third-party dependency is planned.

## 7. User interface

- **Providers panel:** installed version, lockdown result, connected or not, plan, limit
  windows and reset time where reported, Connect and Disconnect.
- **Per agent, Arogo included:** provider, then model, then consent when first needed.
- **Usage** shows tokens as "subscription usage", separate from dollars, never "$0" or "free".
- **Limit reached or login expired:** a clear message, the reset time if known, and Retry or
  Connect. Arogo never waits and resumes by itself.

Installing a CLI stays a one-time step outside Arogo. Claude sign-in may ask for a pasted code;
whether that works without a terminal is unverified and is tested first in milestone 1.

## 8. Milestones

One branch and pull request each; every merge needs approval.

1. **Claude Code, API only:** runner, codec, lockdown check, consent, migration, adapter. Live
   conversation, tool call and agent creation.
2. **Codex:** adapter on the same runner, with limits and model list.
3. **UI:** providers panel, per-agent selection, sign-in, usage and errors.
4. **Cross-provider validation:** the full table below, results documented.

Adaptive learning starts after milestone 4. Cloud APIs keep mocked tests and $0; replacing the
hand-written price file waits until spending is authorized.

## 9. Acceptance

**Offline, in CI, with fake CLI programs:** malformed, truncated, oversized and duplicate
output; wrong model; undeclared tool; unapproved scope; login missing, expired or API-key
type; limit reached with and without a reset time; credits present; stop, timeout and crash
leave no process; restart does not repeat a request; failed lockdown check blocks use;
credentials absent from database, logs, API and prompts; a copied real database migrates with
its history intact; Windows and Linux.

**Live, number of attempts fixed beforehand**, for Ollama, Codex and Claude separately:

| Check | Pass condition |
|---|---|
| Conversation, multi-turn context | correct answer from earlier turns |
| Tool calls, file create and edit | gateway receipts match the real files |
| Agent creation | a valid pending proposal, activated only by approval |
| Engineering demonstration | the operator's verification command passes |
| Permission enforcement | an ungranted tool or path is refused with a receipt |
| Stop and timeout | no process remains; the next message works |
| Limit and expired login | clear state, no fallback; recovers after reset or sign-in |
| Mixed providers | Arogo local with a specialist on each CLI, and the reverse |

Limit exhaustion is tested live only if it occurs naturally; otherwise it is reported as
simulated. Results state live, mocked or untested for every cell.

## 10. Known limitations

- Whether real models produce reliable tool calls through schema replies is **untested**. It
  is the main technical risk and the first thing milestone 1 measures.
- Every step resends the conversation, plus the CLI's own overhead (about 13 KB per request for
  Codex), so agents use an allowance faster than normal CLI use. The allowance is shared with
  the operator's other use of the same plan.
- Codex may make extra model requests within one step and has no output limit.
- `codex app-server` is labelled experimental, and CLI updates can break either adapter; the
  lockdown check then disables it until reviewed.
- Claude models are chosen by documented alias; the exact model is recorded from the reply.
- Lockdown was tested on Windows only. Linux must pass before it is supported there.
- Voice, images and CLI-native tools are not available through these providers.

## Deferred: direct ChatGPT sign-in

OpenAI supports [ChatGPT plan usage](https://developers.openai.com/siwc/token-sharing-open-source)
for open-source and locally hosted apps, in preview, through the public Responses API. It would
remove the Codex process and its leftover tools. The provider ID and consent model above allow
adding it later without changing agents.
