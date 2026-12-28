# Adaptive learning: review and proposed contract

Status: implemented after the operator accepted provider validation on 2026-12-26 and merged in
PR #16; PR #17 fixed a description leak. Results and limits: [learning-verification.md](learning-verification.md). Decisions made
while building: [architecture.md](architecture.md), "Adaptive learning".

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

## What the code review changed (2026-12-23)

| Earlier plan | Problem found | Now |
|---|---|---|
| Learn only from runs that failed a check and then passed | Stricter than the operator's "verified runs"; runs that pass first time could never be used | A currently passing operator check is enough; an earlier failure is only shown as a hint |
| Summary holds tool names, statuses and errors | Arogo could not see what the fix was, so a lesson would be guesswork | Add short excerpts of failed check output and of the edits that followed |
| Host puts the summary in Arogo's message | Text from files and tools would arrive with the operator's authority | Arogo reads it through a tool, as untrusted data |
| Link to the source run, no schema change | Nothing stores the link | One nullable column on `runs` |
| Context-sharing consent "if existing" | Arogo may now run on Claude while the specialist is local; Arogo's consent never named another agent's work | Named confirmation for each such lesson (decision 5 below) |
| "$0" | A subscription lesson uses plan allowance | $0 API spending; usage stays counted per subscription |

## Contract for the first milestone

1. **Trigger.** "Learn from this" appears on a finished reply whose operator verification passed
   and is still current, as computed by `evidence()`. (Since tightened: its one verdict must be `passed`;
   see "One verdict" in [architecture.md](architecture.md).) The host checks this again; a model's claim
   never counts. It is refused while Arogo is busy, for Arogo's own runs, and when that run
   already has a lesson run that is active or succeeded. Agents without a verification command
   cannot be learned from yet.
2. **Reflection.** One ordinary Arogo run through the existing engine, limits and receipts. Its
   message is fixed host text naming the agent and run. `runs.learned_from` records the source.
3. **Evidence tool.** `read_run_evidence`, read-only, returns only the run named by
   `learned_from`; any other run is denied. At most 8 KB: the request, tools with statuses and
   errors, failed check output, bounded edit excerpts, and the approved skills this
   request already activates, marked untrusted. In a lesson run,
   `propose_skill` is refused until this was read. The tool is added to Arogo by the same one-time
   upgrade that added earlier management tools.
4. **Proposal.** Existing `propose_skill` and `propose_skill_assignment`, or neither: "nothing
   worth learning" is a valid result. At most one skill per lesson run. The host checks that the
   source request would activate the skill's keywords; otherwise Arogo may correct them. The skill
   card shows how many of the agent's other past requests it would load on, so broad keywords are
   visible before approval.
5. **Approval, unchanged.** Skill and assignment stay separate decisions. The skill card adds the
   source run, and an existing revision's changes when it is a revision.
6. **Results, derived.** Per revision: runs that loaded it and how many passed verification.
   Shown as counts, never as proof that the skill caused them.

Expected and kept: assigning a skill changes the agent, so an agent on a subscription asks for
consent again. Rollback is assigning an earlier approved revision.

**Invariants:** no skill grants a tool; nothing is active without both approvals; no background or
automatic learning; no automatic retry; injected text can at most cause a proposal the operator
reads before deciding. Not included: facts and preferences (use `memory_*`), unverified runs,
merging or archiving skills.

## Changes needed

| Part | Change |
|---|---|
| Migration 011 | `runs.learned_from`, nullable reference to `runs(id)`; one active or succeeded lesson per source |
| `runs.py` | Bounded evidence summary beside `evidence()` |
| `architect.py` | `read_run_evidence`; the lesson checks around `propose_skill` |
| `api.py` | One route to start a lesson from a run; outcome counts in `GET /skills` |
| UI | "Learn from this" on verified replies; source and counts on the skill card |

No new engine loop, skill store, approval type or dependency.

## Order of work

1. **Measure first, local only: done**, results below.
2. Migration, evidence tool, checks and offline tests.
3. Route and UI, browser tests.
4. Live acceptance, then one pull request for operator approval.

## Acceptance

**Offline:** unverified, stale, running, foreign and already-learned runs are refused; the evidence
tool denies other runs; text injected through a file or tool output cannot activate or grant
anything; a lesson that proposes nothing; bad keywords; cancellation and restart; a copied real
database migrates unchanged; another agent's content never reaches a non-local model unconfirmed.

**Live, local:** the model already passes the current benchmark, so those tasks cannot show
improvement. Use a project with a convention that its check enforces and the request does not
mention. The agent fails, recovers and passes; the operator learns from it; then a **different**
task in a new conversation runs 5 times with the skill and 5 without, fixed beforehand. Report first-check
passes, steps and tokens for both, including no improvement or a worse result.

## Operator decisions (2026-12-23)

1. Learning is initially started manually, from verified runs.
2. Arogo writes proposed lessons from agent execution summaries.
3. Every new skill or revision requires explicit operator approval.
4. Any run that currently passes its verification command qualifies, whether or not a check failed
   earlier.
5. Learning may use any configured provider. Sending another agent's evidence to an external
   provider needs explicit confirmation each time.
6. Prefer reusable, measurable improvements; avoid redundant skills, context growth and
   speculative lessons. Implementation waits for provider validation after 2026-12-26.

## Feasibility experiment (2026-12-23, local, $0)

`qwen3.5:9b-q4_K_M` through the real engine, isolation and skill proposals, on temporary data. The
evidence tool was a stand-in; no product code changed. Pass rules and attempts were fixed before each
round. Three small Python projects each had a check with rules the request did not mention; a fourth
had nothing to learn. One project's source run never passed its check, so it was correctly not
eligible and gave no lesson.

| Case | Round 1 | Round 2 (revised) |
|---|---|---|
| Lesson states every hidden rule and loads on a different task in that project | 4/4 | 4/4 |
| Stays unloaded on the other two projects' requests | 1/4 | 4/4 |
| Nothing to learn: proposes nothing | 2/2 | 2/2 |
| Lesson already approved: proposes nothing new | **0/2** | 2/2 |

Between rounds the evidence gained the approved skills that already apply, and the request asked
for one to four specific keywords. The first round did not count loading on other projects as a
failure; the second did. Round 2 reused the same projects, so it shows the two faults were fixed, not
that the wording works in general. Lessons were 254 to 524 characters and took 16 to 34 seconds.

**Comparison** on one new task, five runs each, alternating, using the first passing lesson:

| Mean per run | With the lesson | Without |
|---|---|---|
| Passed its first check | 5/5 | 0/5 |
| Verified in the end | 5/5 | 5/5 |
| Model steps | 5 | 11 |
| Input tokens | 10,119 | 31,581 |
| Output tokens | 669 | 1,529 |
| Seconds | 10.3 | 24.6 |

The lesson saved work; it did not change the final result, because the agent recovers from its check
either way. One project, one task and near-identical repeats: this shows the mechanism can help where a
project has unstated rules, not a general improvement.
