# Adaptive learning: review and proposed contract

Status: proposal, not implemented. Needs operator approval of the decisions below.

## What Hermes Agent does (documentation read 2026-12-22)

Sources: [memory](https://hermesagent.com/docs/user-guide/features/memory),
[skills](https://hermesagent.com/docs/user-guide/features/skills),
[curator](https://hermesagent.com/docs/user-guide/features/curator),
[repository](https://github.com/NousResearch/hermes-agent) (README states MIT).
Documentation only; its source was not reviewed and no code is copied.

- Small memory files, loaded into the prompt as a snapshot at session start.
- Skills the agent writes and patches itself, prompted by repeated workflows, resolved
  dead ends and user corrections. Only an index is always loaded; bodies on demand.
- A background review replays the conversation with memory and skill tools only.
- A curator tracks use, marks agent-written skills stale, then archives them with rollback.
- Write approval exists but is **off by default**. The pages read describe scans and
  lint, but no test that a learned skill improves results.

## Mapping to Arogo

| Idea | Arogo today | Gap |
|---|---|---|
| Learn a procedure from experience | `propose_skill`, immutable revisions, digests | nothing starts it from a finished run |
| Load only when relevant | keyword / `#id` activation | none |
| Review before use | separate skill and assignment approvals | none; stricter than Hermes, keep |
| Evidence that work succeeded | receipts, operator verification command | not used as a learning signal |
| Usage tracking | `runs.skills` records loaded revisions | never summarized against outcomes |
| Rollback | pin any approved earlier revision | none |
| Facts | `memory_*` with source, run and revision | none for this milestone |

Not adopted: unapproved writes, a background model loop, LLM consolidation, automatic
archiving, prompt-snapshot memory files, a second skill store.

## Proposed first milestone

1. **Trigger, deterministic.** A finished run is a learning candidate only if its receipts
   show the operator's verification command passing on current files after an earlier
   failed check or tool error in the same run. The model's claim never counts. The
   operator starts learning from that reply; nothing runs in the background.
2. **Reflection, one ordinary run.** The host gives Arogo a bounded digest of that run
   (request, tool names, statuses, errors, check output), marked untrusted. Arogo uses the
   existing `propose_skill`, or proposes nothing. Same engine, limits and receipts.
3. **Approval, unchanged.** Existing skill and assignment cards, plus a link to the
   source run.
4. **Verification, derived.** For each skill revision show runs that loaded it and how many
   passed verification, from `runs.skills` and receipts. No score is stored or invented.
5. **Revision and rollback, unchanged.** A later lesson proposes a new revision; the
   operator can pin the previous one.

Invariants: skills never grant tools; no lesson is active without both approvals; a run
is refused if it would send another agent's content to a non-local model without existing
context-sharing consent; one source run yields at most one pending proposal; $0.

Acceptance (local, live): an agent fails then passes a check; the operator learns from
it; the approved skill loads on a similar held-out task; the same task is run a
predetermined number of times with and without the skill and both results are reported,
including no improvement. Also covered: unverified run refused, injected instructions in
tool output cannot grant or activate anything, cancellation and restart.

## Decisions for the operator

1. Learning starts by an operator click (recommended), or automatically after each
   qualifying run, still ending in a pending proposal.
2. Arogo writes the lesson (recommended: it already holds `propose_skill`), or each agent
   receives that tool. The first means Arogo reads a digest of another agent's run.
