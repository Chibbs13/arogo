# Arogo

Build an original, local-first platform where persistent agents share one engine.
Prefer small, deterministic implementations; use inference only for language and judgment.

Start with `skills/platform-build/SKILL.md`. Load companion skills only as needed:

- `agent-runtime`: engine, providers, persistence, tools, permissions and budgets.
- `agent-architect`: master agent, agent design and delegation.
- `author-skills`: skill creation, sourcing and evaluation.
- `build-chat-ui`: messaging interface and interaction design.
- `verify-build`: tests, debugging, review and evidence for completion claims.

Current work and its order are in `docs/progress.md`: close Phase 5A, then the
hybrid-architecture roadmap. Merges and major architectural changes need operator
approval. Billing, model routing and token calibration are frozen (maintain, do not
extend). Local remains the default; application and run spending limits default to $0.
Model selection never grants tools, skills or permissions. Keep provider
logic behind the shared contract; deny unknown capabilities and permissions. Never
silently select a paid provider. Skills are instructions only and never grant tools.
Paid attempts reserve exposure atomically before dispatch; cancellation and restart
must retain uncertain charges. Keys and model preferences never grant spending or
context sharing. Use mocked cloud transports in tests; live paid calls require
separate operator approval. Never reset spending when starting a new conversation.

Use `src/arogo`, `tests` and `frontend`. In this checkout `.venv` is a WSL environment:
run `.venv/bin/python -m pytest -q` from WSL. The native Windows environment is
`.local\windows-check\Scripts\python.exe` (run `-m pytest -q`, `-m ruff check .` and
`-m ruff format --check .`). Document significant decisions in `docs/architecture.md`
and actual verification in the phase verification documents. In `frontend`, run
`npm run check`, `npm run build` and `npm test`; browser tests require a built UI and
the selected Python environment (`AROGO_PYTHON`). `frontend/node_modules` was installed
from WSL, so on Windows build with `wsl -e sh -c "cd <repo>/frontend
&& npm run build"` and run checks/tests with Windows Node directly:
`& 'C:/Program Files/nodejs/node.exe' node_modules/typescript/bin/tsc --noEmit`,
`... node_modules/eslint/bin/eslint.js .` and `... node_modules/@playwright/test/cli.js test`
with `$env:AROGO_PYTHON` set to the absolute native Python path. The backend owns identities, permissions and
persisted messages. Review staged changes before committing; keep secrets,
runtime state and personal configuration out of Git. The approved license is
Apache-2.0. Verify the authenticated personal GitHub destination with the user
before using a new destination. The confirmed destination is `Chibbs13/arogo`.
This project has no Axiom dependency or repository relationship.

## Engineering workflow

Before implementation, define the contract, trust boundaries, permissions,
invariants and observable acceptance criteria. Inspect existing components first.
Preserve one engine, configuration authority, tool gateway and provider contract;
consolidate rather than add duplicate paths or speculative layers.

For defects, write and run a failing regression before fixing the mechanism. Cover
denial, invalid input, cancellation, recovery and platform behavior where affected.
Enforce least privilege at the shared gateway and resource boundary; fail closed.
Never weaken a guard or test to obtain a pass.

Work in small, independently testable milestones on the phase branch. Run focused
tests immediately after meaningful changes, plus relevant lint/type checks. Check
Windows and WSL early for platform-sensitive changes. Use existing pytest, Ruff,
TypeScript, Playwright and CI; reserve full regressions/live acceptance for milestone
and release boundaries. Distinguish mocks, real execution and unverified behavior.

Keep `docs/progress.md` concise: current milestone, contract/acceptance, completed
checks, blockers, checkpoint and exact next action. Update it before interruption
or handoff. Review tracked, staged **and untracked** source files. Commit coherent
milestones after focused checks pass; do not accumulate a phase uncommitted. If Git
writes are blocked, record that blocker and provide exact checkpoint commands;
never bypass sandbox restrictions. Preserve pre-existing work and runtime data.

Before merge to main: resolve critical security findings, pass required regressions
and acceptance checks, document architectural decisions and inspect the full diff.
Use existing CI as the release gate. No claims of live success without evidence.

Keep routine tests offline. Live smoke checks require an explicitly selected local
model and isolated temporary data. A proposal is not an agent: activation requires
an API decision from the user. Chat text and model output cannot grant permissions.
Scoped tools require exact version/schema and resource digests; dispatch and fresh
authorization belong to the shared gateway. Never replay uncertain effects. Keep
arbitrary execution disabled unless kernel isolation verifies successfully.

Voice uses one explicit offline Vosk model and browser voices with `localService=true`.
Never add a cloud speech fallback or call the agent model for speech. Routine tests
use synthetic audio/voices; report physical microphone/speaker checks separately.
