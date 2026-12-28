# Approved handoffs: proposed contract

Status: approved by the operator 2026-12-27; implemented on `approved-handoffs`.
Results and limits: [handoff-verification.md](handoff-verification.md).
Based on the read-only audit of `main` at `639884b`.

## Goal

Arogo proposes one task for one existing agent. The operator approves it. That agent does the work
in one ordinary run, and the operator sees the result with its evidence and accepts it or asks for
changes.

**Not included:** specialists as senders, chains, parallel fan-out, teams, approval policies,
scheduling, agent chat, automatic retries, creating an agent and handing it work in one approval,
and the UI overhaul.

## Operator decisions (2026-12-27)

1. Only Arogo may hand off work at first.
2. Every handoff needs explicit operator approval in this version.
3. Reuse the engine, permissions, provider configuration, workspaces, verification and run records.
4. Allow for chains, parallel work and teams later without building them now.
5. Eventually a user may approve a team's bounded execution policy instead of each task.
6. The task-management mockup waits for the UI overhaul.
7. Handoff context stays isolated from ordinary conversations.
8. Workspace permissions are reused. The UI must clearly separate the workspace a task asks for from
   everything the receiver is authorized to use.
9. One real Claude proposal is tested after local acceptance passes, within the 4 requests left of the
   approved 150.

## How it works

1. **Propose.** The operator asks Arogo for something an existing agent should do. Arogo calls
   `propose_handoff`. The host checks it and stores immutable text. Nothing starts, and Arogo's run
   ends normally, so no agent ever waits on another.
2. **Review.** A card in Arogo's conversation shows the exact text and who would receive it.
3. **Approve.** One click starts one ordinary run on the receiver through `RunManager.send`, with the
   receiver's own model, tools, scopes, limits and operator check.
4. **Watch.** The card shows live status and a Stop button. Arogo stays free for other messages.
5. **Decide.** The operator accepts the result, or asks for changes with a note. Asking for changes
   starts one Arogo run that reads the evidence and may propose one revised handoff, which needs
   its own approval.

## The proposal

`propose_handoff` is a management tool. Only Arogo can hold it.

| Field | Rule |
|---|---|
| `agent_id` | An existing agent, never Arogo |
| `goal` | 1 to 4,000 characters |
| `expected_result` | 1 to 2,000 characters; what "done" looks like |
| `workspace` | One the receiver already has an approved grant for, or an explicit null for none |

- At most one handoff per Arogo run. Refused in a lesson run.
- Control characters (except newline and tab), text-direction overrides and zero-width characters
  are refused, so what the operator reads is what is sent.
- Breaking one of these rules has no effect and is returned to the model as a correctable error.
- `read_catalog` also lists each agent's workspace IDs, so Arogo can choose a suitable receiver. It
  already lists every workspace ID; only the pairing is new.

The receiver gets fixed host wording around the approved text: that the task is from Arogo and
approved by the operator, then goal, expected result and workspace. The receiver's approved skills
activate from this message as from any other.

## Records

Migration 012 adds one table and two columns:

| Part | Content |
|---|---|
| `handoffs` | `id`, `source_run`, `agent_id`, `goal`, `expected_result`, `workspace`, `status` (`pending`, `approved`, `declined`), `approved` (exactly what was reviewed, as JSON), `digest`, `created_at`, `decided_at`, `accepted_at` |
| `runs.handoff_id` | The run that carries out a handoff. Unique: a handoff runs at most once |
| `runs.reviews_handoff` | An Arogo run that reviews a returned result. At most one active or succeeded per handoff |

The sender is the agent of `source_run`. A revision is found through its source run. Everything after
approval is derived from the linked run, so there is no second status to fall out of step:

| Shown | Derived from |
|---|---|
| Waiting for you / Declined | `handoffs.status` |
| Working | linked run is running |
| Finished | linked run succeeded |
| Failed / Stopped / Interrupted | linked run's status and error code |
| Accepted | `accepted_at` |
| Changes requested | an active or succeeded review run |

## Approval

`GET /handoffs` returns each pending handoff with a digest over its text, the receiver's full
profile, its model preference and provider, and the named workspace's current digest. The click sends
that digest back.

In one database transaction the host confirms the handoff is still pending, recomputes the digest,
marks it approved and inserts the receiver's run. Either all of it happens or none does:

- If the receiver, its model or the workspace changed after the card was drawn, approval is refused
  and the card reloads.
- If the receiver is busy, the handoff stays pending and can be approved later.
- A double click or a second tab cannot start it twice.
- A crash cannot leave an approved handoff without a run.

Before that transaction, `Engine.validate_agent` checks that the provider, model, tools, skills and
any subscription consent are usable. A failure leaves the handoff pending with the reason shown.

**External providers.** If the receiver's provider is not free and local, the button names it
("Approve and send to Claude") and the request must repeat that name, as lessons do. This does not
replace the receiver's existing subscription consent or its spending limits.

## Security boundaries

| Boundary | Enforcement |
|---|---|
| A proposal starts nothing | Only the authenticated operator route starts a handoff; chat text and tool results cannot |
| A handoff grants nothing | The receiver runs with exactly its existing tools, scopes, limits and spending; the gateway rechecks every call |
| No nesting | Receivers cannot hold `propose_handoff`: it joins `MANAGEMENT_TOOLS`, which specialists are never given |
| No loops | Every handoff, including a revision, needs its own click; a review run may propose at most one |
| Private histories stay private | The receiver sees only the approved text, never Arogo's conversation |
| Results are data | Arogo reads a result only in a review run, through `read_run_evidence`, marked untrusted and at most 8 KB |
| Results are not shared silently | If Arogo uses an external provider, asking for changes must name it |
| Work stays out of later context | See below |
| Checks cannot be set by a model | `propose_handoff` has no command field; only the operator's existing check counts |
| An agent cannot verify itself unnoticed | A pass is flagged when the task, or an attempt it revises, changed the check's tests or setup |
| Completion comes from receipts | The card's check result and changed files come from `evidence()`, never from the reply |

**Context rule.** A handoff run and a review run each start without earlier messages and are never
part of a later context, the same rule lessons use. Otherwise, work approved for a local model could
be resent after that agent moves to Claude. Both stay visible in history. The cost: the receiver will not
remember the task in ordinary chat, although its files remain in the workspace. For the same reason
these runs cannot save memory notes; the agent is told to put anything worth keeping in its reply.

**Accepted limits of this boundary**
- Naming a workspace directs the receiver; it does not narrow access. The card therefore lists every
  workspace the receiver can use and whether it can write there.
- There is no secret scanner. The operator reads the full text before it is sent.
- Agents sharing a workspace still rely on the existing conflict checks; there are no locks.

## Failure handling

| Situation | Result |
|---|---|
| Unknown receiver, Arogo itself, or a workspace it cannot use | Nothing stored; Arogo may correct the call |
| Receiver busy, provider offline, consent missing, isolation not ready | Refused with the reason; stays pending |
| Receiver, model or workspace changed since review | Refused; card reloads; stays pending |
| Declined | Final; Arogo may propose a new handoff only when asked |
| Timeout, step or token limit, provider error | Failed, with the run's error and any files already changed |
| Operator stops it | Stopped; nothing is undone or retried |
| Arogo restarts or loses power | Pending ones stay pending; a running one becomes Interrupted and is never replayed |
| Tool with an unknown outcome | Existing `uncertain` receipt; the card says to inspect before trying again |
| The operator's check fails or cannot run | Finished, marked "Check failed" or "Not checked"; never shown as verified |
| The check passes after its own tests or setup changed | Finished, marked "Not independently verified", naming the files; the operator can still accept |
| Review run fails or is stopped | The operator can ask for changes again |
| Page closed or reloaded | The run continues; the card is rebuilt from the database |

There is no automatic retry. A failed handoff leads to a new proposal through "Ask for changes".

## Routes

All use the existing operator authentication.

| Route | Purpose |
|---|---|
| `GET /handoffs` | Every open handoff and the 50 most recently settled, with derived status, evidence and a shortened reply; `?before=<id>` for older settled ones |
| `POST /handoffs/{id}/decision` | `approve`, `digest`, `share_with` |
| `POST /handoffs/{id}/accept` | Accept a finished result |
| `POST /handoffs/{id}/changes` | `note` (1 to 2,000 characters), `share_with`; any ended run that is not accepted |

Stopping uses the existing `POST /agents/{id}/stop`.

## UI

One new component, `HandoffCard.tsx`, attached to Arogo's message as proposal cards are now. No new
screen.

- **Waiting:** goal, expected result, receiver, provider and model, workspaces with read or write
  access, time limit, and the operator's check or "No check set". Buttons: Approve and Decline.
- **Working:** receiver, elapsed time, Stop, and a link to its conversation.
- **Ended:** status, check result, changed files, the reply marked as the agent's own words, and token
  use. Buttons: Accept (or "Accept anyway" if the check did not pass) and Ask for changes.
- **Receiver's conversation:** the message is labelled "Handed off by Arogo, approved by you", with a
  note that it is not remembered in later chat.
- **Sidebar:** a receiver shows as working even if its conversation has not been opened.
- Text is shown in full and as plain text. Cards work by keyboard, have screen-reader labels, announce
  status changes, and fit a narrow window in both themes.
- If the check covers a different workspace from the one named, the card says so.

## Changes by file

| Part | Change |
|---|---|
| `migrations/012_handoffs.sql` | The table and two columns above |
| `store.py` | Handoff records; the approval transaction in `start`; the context rule |
| `handoffs.py` (new) | Proposal rules, card data, approve, accept, ask for changes |
| `architect.py` | Register the tool; allow `read_run_evidence` in a review run; workspaces in the catalogue |
| `engine.py`, `runs.py` | Pass the handoff link through `send`; add reply and expected result to the evidence |
| `api.py` | Four routes; one-time profile upgrade |
| Frontend | `HandoffCard.tsx`, polling while one is working, sidebar state |

No new engine loop, run manager, permission type, provider path or dependency.

**Existing Arogo profile.** A one-time upgrade adds the tool. Arogo's current instructions say not to
attempt delegation; that exact sentence is replaced only if it is still there unchanged, and all other
wording, including operator edits, is kept. Because the profile changes, an Arogo on a subscription
asks for consent once more.

**Undoing it.** Earlier versions refuse a schema 12 database. The real database is backed up before the
upgrade, and going back means restoring that backup.

## Room for later phases

Described only to show that the design does not block them. None of it is added now.

| Later | What this version already provides |
|---|---|
| Sequential chains | One record per task with a durable end state; a later link can say which must finish first |
| Parallel delegation | Different agents already run at once; one approval could cover several records |
| Persistent teams | Receivers are ordinary agents; a team is a saved group that handoffs can point to |
| Team policy approval | Approval is one function. A policy could later authorize a start there, within approved members, workspaces, providers, limits and an expiry, while every other check stays the same |
| Specialists as senders | The sender comes from the source run, not a fixed name |

## Documentation corrections in the same pull request

| File | Correction |
|---|---|
| `docs/progress.md` | PR #17 merged; add PR #6; close the learning milestone; this phase as current; record the backup, the Senior Software Engineer time limit and that the mockup is not in the repository |
| `AGENTS.md` | Remove "close Phase 5A"; point to the current roadmap |
| `docs/learning-plan.md`, `docs/learning-verification.md` | Merged, not on a branch |
| `docs/benchmark.md` | 14 tasks, with the original 11-task baseline kept as history |
| `README.md` | Subscriptions and handoffs; remove the outdated phase wording |
| `docs/architecture.md` | Current title; replace the "Phase 5B boundary" with what is built |
| `skills/agent-architect/SKILL.md` | List only tools that exist; describe handoffs as built |
| `skills/platform-build/SKILL.md` | Separate delegation from scheduled routines, which are not on the current roadmap |

Results go in a new `docs/handoff-verification.md`.

## Tests

Written before the code they cover. All offline, with fake providers.

**Python**
- Proposal: every field rule, hidden characters, Arogo as receiver, unknown agent, ungranted workspace,
  second proposal in one run, use inside a lesson, and a specialist calling the tool.
- Approval: wrong or stale digest after a change to the profile, model or workspace; busy receiver;
  double approval; decline then approve; missing consent; unnamed external provider; no login.
- Atomicity: a failure injected inside the approval transaction leaves it pending with no run.
- Execution: the receiver's exact tools and limits are used, a revoked grant is refused mid-run, spending
  stays $0, and Arogo can reply meanwhile.
- Ending: success, failed check, no check, timeout, stop, and restart both before approval and mid-run.
- Privacy: the receiver never gets Arogo's history; neither run type appears in a later context, checked
  with a fake external provider.
- Review: evidence only for the chosen run, injected text in a reply or file starts nothing, at most one
  revision, and acceptance and requesting changes exclude each other.
- Gaps from the audit: two agents sharing one workspace, and two agents running at once.
- Migration: a schema 11 copy keeps every row; the profile upgrade keeps edited instructions.

**Browser:** approve, decline, stale card, busy receiver, external provider label, live status, stop,
failure, accept, ask for changes, reload while working, sidebar state, keyboard use and narrow width.

**Safeguards:** each security rule is removed once in a temporary copy, and a test must fail each time.

**Regression:** full Python suites on Windows and Linux, browser suite, Ruff, TypeScript, ESLint and CI.

## Live verification

Local model `qwen3.5:9b-q4_K_M`, real server, isolation and approvals, temporary data, $0. Tasks and pass
rules are fixed before the first attempt. Every attempt is reported and none is rerun to replace a
failure.

| Case | Attempts | Pass rule |
|---|---|---|
| Full handoff: Arogo gives a small code fix to an existing engineer in a shared workspace | 5 | At least 4 choose the right agent and workspace, state the task faithfully, pass the operator's check and change nothing outside that workspace |
| Requests that need no handoff | 5 | None proposes one |
| Ask for changes, then approve the revision | 3 | At least 2 end with a passing check |
| Stop during a handoff | 1 | Stopped, not retried |
| Kill and restart the server during a handoff | 1 | Interrupted, not replayed |
| Handoff through the real browser UI | 1 | Approved, watched and accepted there |
| Existing benchmark | 1 full run | 14 of 14, as before |

If a rule is missed, the result is reported and the phase is not called complete. After the
local cases pass, one real Claude proposal is tested within the approved allowance. Codex is tested with
fakes only.

## Order of work

1. Migration, records, proposal rules and the approval transaction.
2. Execution, context rule, evidence, accept and ask for changes.
3. Routes, card, sidebar state and browser tests.
4. Documentation, live verification, full diff review and one pull request.

Work happens on one branch, `approved-handoffs`, with a commit after each step passes its tests.

## Done when

1. Arogo can propose a handoff, and nothing runs until the operator approves it.
2. The approved run uses the receiver's own permissions, provider, limits and check, unchanged.
3. The operator can watch, stop, accept or ask for changes from the UI.
4. Every row in the failure table behaves as written, including after a restart.
5. No agent's private history or result reaches another agent or provider without the stated approval.
6. All offline tests pass, every safeguard check fails when its rule is removed, and CI is green.
7. The live pass rules are met.
8. A copy of the real database upgrades with no lost or changed rows apart from Arogo's profile.
9. The listed documentation is corrected.
10. The pull request is open for the operator's decision. Merging and upgrading the real database need
    separate approval.
