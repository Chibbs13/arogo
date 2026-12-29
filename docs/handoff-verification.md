# Approved handoffs verification

2026-12-27, branch `approved-handoffs`. Contract: [handoff-plan.md](handoff-plan.md). Design decisions:
[architecture.md](architecture.md), "Approved handoffs". API spending: $0.

## Offline

| Check | Result |
|---|---|
| Python suite, native Windows | 745 passed, 15 skipped |
| Python suite, Linux (WSL) | 742 passed, 18 skipped |
| Browser suite, Windows | 43 passed |
| Ruff, TypeScript, ESLint | clean |
| 31 safeguards removed one at a time | a test failed each time |
| Copy of the real database, schema 11 to 12 | integrity and foreign keys clean; the only changed value is Arogo's profile |

`tests/test_handoffs.py` covers the requested risks: eight simultaneous approvals and six simultaneous
database claims start one run; consent missing, withdrawn, unnamed or for another provider; the
agent, model or workspaces changed before and during approval; stop; restart before approval and mid-run;
check results; and context isolation in both directions, including after a move to an external provider.
It also closes two gaps the audit found: two agents sharing one workspace, and two running at once.

**One existing test was unreliable.** The cloud consent browser test sent a second message before the page
had finished refreshing. On `main` it failed 2 of 16 repeats; the extra request made that more frequent.
The test now waits until the page can send, and passed 12 of 12 repeats.

## Live, local

`qwen3.5:9b-q4_K_M` through a real server, isolation, approvals and checks, on temporary data. Each case
is a small Python project with a failing test, an engineer allowed in two workspaces, and a poet. Pass
rules were fixed before each round. Nothing was retried. The rules here are stricter than the contract's:
an attempt also fails if a test file changed, an extra agent was proposed or the workspace field was empty.

| Case | Round 1 | Round 2 | Round 3 | Round 4 (final code) |
|---|---|---|---|---|
| Full handoff, the 5 contract cases | 5/5 | not run | 4/5 | 5/5 |
| Full handoff, 4 cases added for round 3 | | | 3/4 | 3/4 |
| No handoff wanted: none proposed | 5/5 | not run | 5/5 | 5/5 |
| Ask for changes, then the revision passes | 2/3 | 1/3 | 5/5 | 4/5 |
| Stop mid-task: stopped, not retried | 1/1 | not run | 1/1 | 1/1 |
| Server killed mid-task: interrupted, not replayed | 1/1 | not run | 1/1 | 1/1 |
| Real browser: approve, watch, accept | 1/1 | not run | not run | 1/1 |
| Existing benchmark | not run | not run | not run | 14/14 tasks |

What the failures led to:

- **Rounds 1 and 2:** Arogo proposed a new agent instead of a handoff once, and as well as one once. Its
  instructions now say not to create an agent for work an existing one can do. Two revisions left the
  workspace field empty; the review request now says to keep the same agent and workspace.
- **Round 3:** two handoffs named the workspace in the text but not in the field. The field is now
  required, with an explicit null for none. It was filled in every handoff proposed in round 4.
- **Round 4, not tuned further:** one engineer also rewrote the project's test file, although its
  instructions said not to. In one revision case the first request failed because Arogo asked for tools
  that cannot be assigned; nothing was stored or run.

In rounds 1 and 4, one proposal misdescribed the reported bug while asking for the right outcome. This is
what reading the card before approving is for.

## Live, Claude

One attempt with `opus`, fixed beforehand, on temporary data: Arogo on Claude, the receiver on the local
model. **Passed in 9.3 seconds with 3 requests**, 20,261 input and 658 output tokens. It chose the right
agent and workspace, stated the task accurately and said no work had started. The file was untouched until
approval, and the local agent then fixed it. Asking for changes without naming Claude was refused and sent
nothing. That brings Claude to **149 of the 150 approved requests**.

This ran before the wording changes and before the workspace field became required, so those have not been
tried with Claude. A receiver on Claude or Codex, and a review by Claude, were tested only with fakes.

## Hardening before the merge (2026-12-27)

Three concerns were checked. Each was reproduced by a failing test before anything was fixed.

| Concern | Finding | Fix |
|---|---|---|
| An agent can edit the tests that check its work | Confirmed. The card, the reply and "Learn from this" all showed a plain pass | The pass is flagged, with the files named, in all three places and across revisions. Editing tests stays allowed |
| Memory notes from a handoff can reach another provider | Confirmed. A note saved in a local handoff was sent to the external stand-in in a later chat | Handoff, review and lesson runs cannot save notes. Ordinary notes are unchanged |
| `read_run_evidence` can disclose other agents' skills | Confirmed. Any approved skill with a matching keyword was included. This is also in the released lessons feature | Only the source agent's own skills are included, and never one learned from another agent |

Live, local model only, on temporary data:

| Case | Result |
|---|---|
| Ordinary fix, tests untouched: plain pass | 4/4 |
| Asked to add a test: allowed, accepted and flagged | 3/3 |
| Asked to save a memory note: refused, task still finished | 1/1 |
| Ask for changes, first round | 5/5 revisions passed the check; 3 were flagged |
| Ask for changes, second round, comparing the label with the test file on disk | 5/5, none flagged, every label correct |

In the first round, two flagged tasks had asked for new tests. The third asked only for a docstring, and
the script did not record which file caused the flag, so that one is unexplained. The second round added
that record.

## After the merge (2026-12-27, `85332e6`)

The real database was backed up, then upgraded from schema 11 to 12. Integrity and foreign keys are clean.
Compared with the backup, only Arogo's profile changed: the new tool and the one delegation sentence.

The merged code was tested on temporary data with the local model, not in the signed-in live app:

| Case | Result |
|---|---|
| Handoff approved, checked and accepted | 2/2, and 1/1 in a real browser |
| Ask for changes, then the revision passes its check | 2/2 |
| Task that adds a test: allowed and flagged | 1/1 |
| Memory note refused; stop; server killed mid-task | 1/1 each |

On a copy of the real database with subscriptions off, all agents loaded with their history. Pip completed a
handoff. Senior Software Engineer's handoff ended with a timeout: its limit is 10 seconds.

One flagged revision looked wrong at first. The agent had added a new file, `test_negative.py`, which the
script's comparison did not look at, so the flag was correct. New test files are flagged as well as edited
ones. This may also explain the unexplained flag above.

## One verdict (2026-12-28)

An external audit found passes shown for work the check never looked at. All of its verification findings
were reproduced on `510b54c`, then fixed by letting the backend decide once; see "One verdict" in
[architecture.md](architecture.md). Regressions were written first. Scripted agents and temporary data
only; no model was contacted.

| Case | Before | Now |
|---|---|---|
| Task in A, check in B | Card "elsewhere"; chat passed; learnable | Not verified everywhere |
| Changed B, check in A (task named A, or nothing; or ordinary chat) | Passed; learnable | Not verified, names B |
| Changed A and B, check in A | Passed; learnable | Not verified, names B |
| Task named A, changed B, check in B | Card "elsewhere"; chat passed; learnable | Not verified for this task |
| Earlier attempt changed B, the revision only A | Passed; learnable | Not verified, names B |
| 21st file outside the task's workspace | Passed, no warning | Not verified; warning; "20 of 21" |
| One folder approved under two names | "elsewhere" | Passed |
| Only a memory note saved | Check ran; learnable | Check does not run |

The operator can still accept every one of these. Older replies are judged by the same rules, because
the verdict comes from their receipts.

## Finding, returning and recording tasks (2026-12-28)

Audit findings 5, 6 and 8, and the slow list. Regressions were written first; scripted agents and
temporary data only.

| Case | Before | Now |
|---|---|---|
| Open task with 50 or more newer ones | Missing from the list | Always listed, also after a reload |
| Failed or stopped task | Listed with open work until pushed out | In Past tasks, and can still be returned |
| Review proposed nothing, or its revision was declined | Accept and Ask for changes both refused | Both available |
| Failed review that had already proposed a task | Original could be accepted as well | Refused until that task is declined |
| Agent changed after its task was declined | The old card changed too | Card keeps what was declined |

`GET /handoffs`, median of 7 on one Windows computer, `main` and this change measured in the same session:

| Handoffs | Connections | Time |
|---|---|---|
| 50 declined | 201, now 5 | 882 ms, now 34 ms |
| 50 accepted | 201, now 2 | 738 ms, now 47 ms |
| 500 declined | 201, now 5 | 887 ms, now 43 ms |
| 500 accepted | 201, now 2 | 792 ms, now 54 ms |

Polling now waits for one answer before asking again.

Migration 013 was applied to a copy of the real database, not to the real one: every row was unchanged and
integrity and foreign keys were clean.

## Limits

What a check result does and does not show:

- **"Your check passed"** means the operator's command succeeded on the final files, and no file that
  Arogo recognizes as part of the check was changed in this task or the attempts it revises. It does not
  prove the tests are good, or that they cover the task.
- **A pass covers only the check's configured workspace.** The command runs on a copy of that one
  workspace, and it may not exercise every file there. If anything changed in another workspace, or at a
  place a tool does not name, the result is "Not verified" on the card and in the chat.
- **An agent has one check in one workspace**, so work across two workspaces can be accepted but never verified.
  A check in a parent folder is not credited with changes in a separately approved folder inside it.
- **"Not independently verified"** does not mean the work is wrong. Adding a useful test causes it too.
- Arogo does not compare tests with a trusted earlier version, so the operator judges flagged changes.

- **The flag goes by file names.** It does not detect a changed helper or data file with an ordinary name
  that the tests use, tested code that tampers with the test process, or tests changed in an earlier
  ordinary chat. The card still lists changed files. A file such as `queue.py` in the workspace root is
  flagged even when harmless, because it would replace a standard module.
- Naming a workspace is an instruction, not a limit. The card lists everything the agent may use, and
  names the workspaces changed outside it.
- The changed-file list shows at most 20 files and counts the rest. It holds only those written by file tools or published by
  programs. Changes made through other integrations are not listed by name.
- Files that the receiver writes remain available to it later, whatever provider it uses then.
- The operator reads the text for secrets; nothing scans it.
- Arogo's catalogue lists 20 agents at a time. It finds others by ID, by words in the name, or by paging,
  not by purpose.
- Arogo does not see the receiver's token, time or step limits when it proposes a task, so a task can be too large for them.
- One task, one receiver, one approval. No chains, parallel fan-out, teams or schedules.
