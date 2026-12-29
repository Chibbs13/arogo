# Adaptive learning verification

2026-12-26, merged in PR #16 (`e3efca2`) and PR #17 (`639884b`). Contract: [learning-plan.md](learning-plan.md).
Design decisions: [architecture.md](architecture.md), "Adaptive learning". API spending: $0. No
subscription requests were used.

## Offline

| Check | Result |
|---|---|
| Python suite, native Windows | 645 passed, 15 skipped |
| Affected suites, Linux (WSL): learning, skills, architect, engine, verification, conversations, permissions | 158 passed |
| Browser suite, Windows | 37 passed |
| Ruff, TypeScript, ESLint | clean |
| Ten safeguards removed one at a time | a test failed each time |
| Copy of the real database, schema 10 to 11 | every existing row identical, no foreign-key errors |

The removal check ran before the keyword rule was tightened; that rule was added test-first.
Lessons through Claude, ChatGPT or a paid API were tested with fakes only.

## Live, local

`qwen3.5:9b-q4_K_M` through the real API route, evidence tool, isolation and approvals, on temporary
data. Small Python projects each had a check with rules the request did not mention. Attempts and
pass rules were fixed before each round; nothing was retried.

A rule lesson passes only if it states every hidden rule, is assigned to the source agent, loads on
a different task in that project, and loads on none of seven or more unrelated requests.

| Case | Round 1 | Round 2 | Round 3 (final code) |
|---|---|---|---|
| Hidden rules stated exactly | 2/2 | 4/4 | 6/6 |
| Rule lesson passes in full | 1/2 | 0/4 | **4/6** |
| Nothing to learn: proposes nothing | 2/2 | 2/2 | 3/3 |
| Already covered by an approved skill: proposes nothing | 1/1 | not reached | **2/3** |

- **Round 1:** one lesson used the keyword "module". The host now refuses any keyword that is not in
  the source request.
- **Round 2:** I had also reworded the instruction to take keywords "from the request". All four
  lessons then used the workspace name. That wording was withdrawn.
- **Round 3:** the original wording with the host rule. Both failures used the workspace name `proj`,
  which every test project shared. The third redundant case re-proposed an approved lesson with
  the extra keyword "project".

These remaining faults were not tuned further, to avoid fitting the wording to these cases. They are what
the approval step is for: the card shows the keywords and how many other recent requests would
have loaded the skill. The host does not refuse workspace names, because a workspace named after one
project is a good keyword.

Two projects (`beacon`, `cobalt`) never passed their own check, so none of their seven runs could be
learned from. In the three examined, the check failed and the agent still ended with a reply that did
not mention it; Arogo's own evidence recorded the failure. The
second round's planned comparison used `cobalt` and therefore did not run.

### Does an approved lesson help?

A different task in a new conversation, five runs with the skill and five without, alternating.
The first lesson that passed was used.

| Mean per run | Round 1 with | without | Round 3 with | without |
|---|---|---|---|---|
| Passed its first check | 5/5 | 0/5 | 5/5 | 0/5 |
| Verified in the end | 5/5 | 5/5 | 5/5 | 5/5 |
| Model steps | 5.0 | 7.2 | 2.0 | 5.2 |
| Input tokens | 9,742 | 16,581 | 3,191 | 10,274 |
| Output tokens | 667 | 1,245 | 270 | 781 |
| Seconds | 10.2 | 19.1 | 4.4 | 12.5 |

The lesson removed the first failed check and 41 to 69% of input tokens. It did not change the final
result, because the agent recovered either way. Learning itself cost 24,000 to 37,000 tokens and 19 to
45 seconds, so for the two
lessons compared it pays back its tokens after about four to five uses.

### Existing benchmark

`scripts/benchmark_tools.py`, three full runs: **42/42**, as before this change. 119 model and 92 tool
calls, 226,420 input and 29,070 output tokens, 430 seconds (before: 118 and 91 calls, 414 seconds).

## After the merge (2026-12-26)

- **Migration of the real database:** backed up and compared first, then 10 to 11. Integrity and foreign
  keys are clean. The only changed value is Arogo's profile, which gained `read_run_evidence`.
- **Persistence, live and local:** an approved learned skill loaded on its topic in three server
  starts out of three, each in a new conversation, and never on an unrelated question.
- **Leak found and fixed:** `read_catalog` showed a learned skill's description, even while pending,
  so evidence read by a local Arogo could reach an external provider in a later chat. A
  regression with a fake external provider failed before the fix. No learned skill existed in the
  real database.

## Keywords that tell the work apart (2026-12-28)

One keyword loads a skill on every request containing it. In round 3 above, 2 of 6 rule lessons used
the workspace name `proj`, and a redundant lesson used "project". In a lesson, the host now also refuses, as
a correctable error:

- a keyword made only of general words from a short fixed list, such as "project", "proj", "file" or "module";
- a keyword that would load the skill on one of the agent's recent requests carried out only in other workspaces.

**Offline:** the refusals were written as failing tests first, with controls for what must stay allowed. Eight ways of
breaking or loosening the check were tried one at a time, and a test failed each time.

**Live, local:** the same model, the real API route and temporary data, with two new projects. The agent had
already done one task for the other project, in its own workspace or in a shared workspace `proj`. Three rounds;
cases and pass rules were fixed beforehand and nothing was retried.

| Case | Passed |
|---|---|
| Rule lesson, one workspace per project | 6/6 |
| Rule lesson, both projects in one workspace | 6/6 |
| Nothing to learn: proposes nothing | 3/3 |
| Already covered by an approved skill: proposes nothing | 3/3 |

Every rule lesson stated each hidden rule, loaded on a different task in that project and loaded on none of eight
unrelated requests. The new check refused a keyword twice ("proj", "project"), and the model corrected both. The
other-workspace rule never had to act live, so it is proven offline only.

Not solved: the host cannot tell two projects apart inside one workspace. A specific name for a workspace they
share would still be accepted. Agents with little history rely on the word list and the operator.

## Limits

- Two projects, one task each and near-identical repeats: this shows help where a project has
  unstated rules, not a general improvement.
- An agent without a verification command cannot be learned from, nor can a run that never passes.
- Arogo may still propose a redundant or too broad skill; the operator must read the card.
- Results on a skill are counts over the latest 200 runs, not proof of cause.
- Arogo cannot refer back to a lesson in later chat, by design.
- Not tested live: lessons through a subscription, a revision of an existing skill, and longer work.
