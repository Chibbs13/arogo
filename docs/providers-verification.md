# Subscription provider verification

2026-12-23, Windows 11 unless stated. Claude Code 2.1.357, Codex 0.179.0. Paid API spending: $0.

## Live: Claude (`haiku` alias, answered by `claude-haiku-5-5`)

`scripts/live_subscription.py`, five attempts per scenario fixed beforehand, new database each:

| Scenario | Passed | Seconds each | Requests each |
|---|---|---|---|
| Two-message conversation with recall | 5/5 | 2 to 3 | 2 |
| Tool call through the gateway, exact arguments and answer | 5/5 | 2.5 | 2 |
| Arogo on Claude creates an agent; proposed, approved, active | 5/5 | 8 to 9 | 3 |

Also live: browser sign-in to the separate profile without a terminal; Stop ended the program
at once and the next message was answered. Requests used: 55 of the approved 150, including 18
while finding the tool-request problem and 2 for Stop.

These are short, near-identical tasks on one model. They do not show reliability on longer work.

**Before the fix:** tool requests through a JSON reply failed. The first smoke run passed only
the conversation; of its 2 tool requests and 11 diagnostic ones, 12 called the tool directly. Validation was not loosened;
the tools are now listed natively.

## Live: files, Sonnet and mixed providers

Attempts fixed beforehand; 52 more requests, 107 of 150 in total. `sonnet` is the Claude alias.

| Check | Model | Passed |
|---|---|---|
| Create a file, then edit one line in a later message; exact file on disk | `haiku` / `sonnet` | 2/2 and 1/1 |
| Conversation, tool call, agent creation | `sonnet` | 2/2, 2/2, 1/1 |
| Write to `../outside.txt`: `path_denied`, nothing written | `haiku` | 1/1 |
| Engineering demonstration: local Arogo, Claude specialist (10 requests each) | `sonnet` | 2/2 |
| Engineering demonstration: Arogo on Claude, local specialist (3 requests each) | `haiku` | 2/2 |

The demonstrations chose the subscription through the app's own controls, and include isolated test
runs, a restart, a new conversation and resumed work. The local model was `qwen3.5:9b-q4_K_M`.
The denial check first reported a failure: Arogo refused the path and ended the run as designed,
but the script expected a chat reply. The script was corrected and the check repeated.

## Live: final Claude checks on merged `main` (`2da3392`)

27 more requests, 134 of 150 in total, $0 API spending.

| Check | Model | Passed |
|---|---|---|
| Agent creation; file create and edit; `../outside.txt` refused | `sonnet` | 2/2 each |
| Conversation; tool call | `opus` | 1/1 each |
| Timeout (shortened to 2 s) ends every program; next message answered | `haiku` | 1/1 |
| Profile never signed in: clear error, no fallback; works again on the signed-in profile | `haiku` | 1/1 |

In the real app, on a copy of a real database: Arogo used `sonnet`, then `haiku`; a specialist on
`qwen3:4b` was moved to `sonnet`, kept it after a reload, and went back to its local model without
changing Arogo's choice. Each reply's recorded provider and model matched the choice.

## Live: Codex (`gpt-6-luna`, 2026-12-25)

ChatGPT Plus, signed in through Codex's own browser page. API spending $0. Attempts were fixed
beforehand; every attempt is listed.

| Check | JSON reply | Native tools, first version | Native tools, final | Time |
|---|---|---|---|---|
| Conversation, two messages | 5/5 | 5/5 | not repeated | 6-8 s |
| Tool call through the gateway | 5/5 | 2/5 | 5/5 | 6-7 s |
| Arogo creates an agent | 3/5 | - | 5/5 | 14-15 s |
| Create and edit a file | 0/3 | 1/3 | 3/3 | 16-18 s |
| Outside the workspace is refused | 0/1 (never tried) | - | 1/1 | 7 s |
| Stop during a reply, then next message | 1/1 | - | 1/1 | - |

One smoke test (conversation) also passed first. In the "final" column only file work ran
after the last change, which removed Codex's sandbox notes. The mixed run below repeated agent
creation and a tool call once each after it.

What failed, and why:

- **JSON reply:** the model said its tools were unavailable, since Codex's own list omitted them.
- **2/5 tool calls:** two replies were refused because Arogo ended the turn before Codex reported
  usage; reproduced offline and fixed. In the third the model repeated the same call.
- **1/3 file work:** the model ended its reply without the needed call. The likely cause is Codex's
  "only permits reading files" note; without it 3/3 passed. The failed replies were not kept.
- **Hidden requests:** Codex sometimes asked its model twice within one step, mostly to look up
  its tools. About 149 requests were used: the part before counting was fixed is estimated from
  token counts (104 steps, about 129 requests).

**Mixed Claude and Codex**, one application, one short attempt each way (5 requests per provider):

| Arogo | Specialist | Creates an agent | Tool call |
|---|---|---|---|
| Claude Haiku | Codex `gpt-6-luna` | pass, 9.5 s | pass, 6.5 s |
| Codex `gpt-6-luna` | Claude Haiku | pass, 13.6 s | pass, 2.6 s |

## Live: final Codex checks on merged `main` (`f6f3908`, 2026-12-26)

Operator approved 60 more requests, internal ones included; 50 were used (one was internal). Every request
was counted as Codex reported it, with a hard stop before the limit. No attempt failed or was
repeated. API spending $0; the plan's weekly window went from 3% to 4%.

| Check | Model | Passed | Time |
|---|---|---|---|
| Demonstration: local Arogo, Codex specialist | `gpt-6.2-sol` | 2/2 | build 46-48 s, resume 24-39 s |
| Demonstration: Arogo on Codex, local specialist | `gpt-6-luna` | 1/1 | creation 13 s |
| Conversation; agent creation; outside workspace refused | `gpt-6-luna` | 1/1 each | 8, 15, 6 s |
| Tool call | `gpt-6-luna` | 3/3 | 7 s |
| File create and edit | `gpt-6-luna` | 1/1 | 18 s |
| Stop, then next message | `gpt-6-luna` | 1/1 | program ended at once |

The demonstrations used 11, 9 and 3 Codex steps and ran in parallel, so times are approximate.
File work, the last two tool calls, Stop and the table below ran with the stricter safety check
described in [architecture.md](architecture.md); it does not change how a turn runs.

**Mixed Claude and Codex, both directions** (`haiku` and `gpt-6-luna`, one attempt each way;
7 requests per provider):

| Check | Arogo on Claude | Arogo on Codex |
|---|---|---|
| Arogo creates a specialist, active only after approval | pass, 9.8 s | pass, 14.5 s |
| It is refused the other provider until the operator consents, then works there | pass | pass |
| A secret told to one agent never appears in requests to the other provider | pass | pass |
| An agent without a workspace grant is shown no file tools | pass | pass |
| The specialist is refused a path outside its workspace; nothing written | pass | pass |

This is not agent-to-agent delegation. Handoffs came later: [handoff-verification.md](handoff-verification.md).

Totals: Codex about 199 of 210 approved requests, Claude 149 of 150 (3 used by the handoff check).

## Real programs against a fake local model (no account or allowance used)

- Safety check passed: Claude Code (Windows), Codex 0.179.0 (Windows) and 0.177.4 (Linux).
- It failed, as it must, with: Claude's own tools on, file mentions on, or three turns allowed;
  Codex sub-agents or image viewing on, or `$` unescaped.
- `gpt-5.5` fails the Codex check and is refused.

## Offline tests with stand-in programs (Windows and Linux)

Malformed, truncated, oversized and unfinished output; wrong model; undeclared tools; wrong types;
missing consent; changed profile; missing, expired or API-key sign-in; plan limits with reset and
restart; paid extra usage and purchased credits; stop and timeout ending every descendant.
A copy of the real database migrated with every row unchanged.

## Not verified

- Codex models other than `gpt-6-luna` and `gpt-6.2-sol`, Codex live on Linux, and work longer
  than the demonstration.
- Detecting paid extra usage on Claude: the field is not in the documentation, so keep extra usage
  turned off in the Claude account.
- Claude Code on Linux, live quota exhaustion, a sign-in that expires while in use (a missing one is
  tested), longer work on `opus`.
- `fable`: whether every plan includes it without usage credits could not be confirmed, so no
  request was sent.
