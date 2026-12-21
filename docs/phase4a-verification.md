# Phase 4A verification: persistent runtime skills

Verified on 2026-12-20, extending `40d3ea0`. Decisions are recorded in
[architecture](architecture.md#phase-4a-persistent-operator-approved-runtime-skills).

## Automated checks

| Check | Result |
| --- | --- |
| Python suite, native Windows Python 3.12 (`.local\windows-check`) | 161 passed |
| Python suite, WSL Python 3.14 (`.venv`) | 161 passed |
| Ruff lint and format | Passed |
| `scripts/smoke_api.py` | Passed |
| TypeScript and ESLint (Windows Node 22.24.0) | Passed |
| Production build (WSL Node 22.22.1, `npm run build`) | Passed |
| Browser suite, native Windows Edge | 15 passed (14 existing + 1 new) |

The baseline before changes was 148 Python and 14 browser tests, all passing; CI was
green on `40d3ea0`. Two existing tests now expect schema 4, and the schema-2 voice
migration test also removes the 004 objects before re-migrating.

`tests/test_skills.py` (13 tests) covers:

- **Persistence and versioning:** identical content returns the same revision,
  changed content becomes revision 2, and revisions survive reopening the store.
- **Integrity:** SQL updates, repeat decisions and deletes are rejected by triggers.
  Tampered content fails the run with `skill_integrity` before any model request.
- **Approval:** an assignment cannot be approved before its skill, a wrong digest
  is refused, decisions are idempotent and final, and rejected skills cannot be
  assigned.
- **Permission boundaries:** drafts cannot carry `allowed_tools`, and an assignment
  changes only `skills`. Skill text that names a tool leaves the request's tool
  schemas unchanged. Arogo cannot assign skills to itself, and specialists cannot
  receive skill tools.
- **Selective loading and isolation:** an unrelated message loads nothing, while a
  keyword or `#skill-id` loads the skill. Pip never receives Euclid's skill. Runs and
  history record the loaded refs.
- **Pinning:** approving revision 2 replaces the revision 1 pin and keeps revision 1.
- **Agent proposals:** new agents accept only approved pinned skills, one revision
  per skill.
- **API flow:** the legacy master profile is upgraded with its name and limits kept.
  A scripted master proposes, the operator approves, the skill is used, and it
  persists across a restart. Removal works, and a cross-origin decision gets 403.
- **Migration:** a schema-3 database migrates to 4 with profiles and history
  unchanged.

The browser test reviews the skill card and its exact instructions. The assignment
stays disabled until the skill is approved; approval grants no tools. The skill note
appears only on the triggered reply, survives a reload, and the skill can be removed
from About.

## Live local model (isolated data)

Explicitly selected `qwen3:4b` through local Ollama, with temporary databases outside
the repository. The script is kept in ignored `.local/phase4a/live_skill.py`.

1. In a database where Arogo had already completed a full Euclid creation exchange,
   Arogo proposed a valid `proof-steps` revision. The next step stopped with
   `token_limit`: the existing byte-based preflight exceeded the 32K local context.
   No assignment was created and nothing was activated.
2. In a fresh database with a seeded `qwen3:4b` Euclid (no tools), Arogo's first turn
   proposed `proof-steps@1` (keywords `proof`, `prove`) and the assignment. It reported
   both as pending.
3. The operator approved both through the API. Euclid's profile became
   `skills=["proof-steps@1"]`, `allowed_tools=[]`.
4. "What is 7 times 8?" loaded no skill (`run.skills=[]`). "Prove that the sum of two
   even numbers is even." loaded `proof-steps@1`, and Euclid's real reply began with
   the skill's required `Proof outline:` heading and numbered steps.

## Normal Windows startup

A consistent SQLite backup and row fingerprints of the normal `data/arogo.sqlite3`
were saved under ignored `.local/phase4a`. The previously running port-8000 process
(old code) was stopped, and `scripts\start-windows.cmd` was started from the user
profile directory.

- `/health` reports Ollama enabled with no provider error. `/speech` reports
  transcription available. `/skills` returns empty lists.
- The database migrated from schema 3 to 4. Runs, messages, usage, tool receipts,
  agent proposals and voice preferences have identical row fingerprints. Pip and
  `senior_software_engineer` are unchanged. Arogo changed only in `allowed_tools`
  (two propose-only tools added) and `instructions`.
- Headless Windows Edge loaded the normal UI with no page errors or failed requests,
  and About shows the Skills row. No messages were sent to the normal database and
  no screenshots of private conversations were taken.

The normal application was left running on port 8000 with the new code.

## Limits and not verified

- Activation considers only the current message; follow-ups without a trigger do not
  load the skill.
- The pre-existing conservative context preflight limits long Arogo conversations
  (live step 1).
- Natural-language quality of skill proposals is model-dependent.
- No physical microphone or speaker checks were repeated; voice code is unchanged.
