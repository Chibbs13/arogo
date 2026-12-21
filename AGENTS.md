# Arogo

Build an original, local-first platform where persistent agents share one engine.
Prefer small, deterministic implementations; use inference only for language and judgment.

Start with `skills/platform-build/SKILL.md`. Load companion skills only as needed:

- `agent-runtime`: engine, providers, persistence, tools, permissions and budgets.
- `agent-architect`: master agent, agent design and delegation.
- `author-skills`: skill creation, sourcing and evaluation.
- `build-chat-ui`: messaging interface and interaction design.
- `verify-build`: tests, debugging, review and evidence for completion claims.

Current scope is Phase 4B: deterministic local model selection (complete; Phase 4A
skills remain). Do not begin Phase 4C (paid providers) or later work without a request.
Model selection never grants tools, skills or permissions. Keep provider
logic behind the shared contract; deny unknown capabilities and permissions. Never
silently select a paid provider. Skills are instructions only and never grant tools.

Use `src/arogo`, `tests` and `frontend`. In this checkout `.venv` is a WSL environment:
run `.venv/bin/python -m pytest -q` from WSL. The native Windows environment is
`.local\windows-check\Scripts\python.exe` (run `-m pytest -q`, `-m ruff check .` and
`-m ruff format --check .`). Document significant decisions in `docs/architecture.md`
and actual verification in the phase verification documents. In `frontend`, run
`npm run check`, `npm run build` and `npm test`; browser tests require a built UI and
the selected Python environment (`AROGO_PYTHON`). `frontend/node_modules` was installed
from WSL, so on Windows build with `wsl -e sh -c "cd /mnt/c/Users/Cman6/Arogo/frontend
&& npm run build"` and run checks/tests with Windows Node directly:
`& 'C:/Program Files/nodejs/node.exe' node_modules/typescript/bin/tsc --noEmit`,
`... node_modules/eslint/bin/eslint.js .` and `... node_modules/@playwright/test/cli.js test`
with `$env:AROGO_PYTHON` set to the absolute native Python path. The backend owns identities, permissions and
persisted messages. Review staged changes before committing; keep secrets,
runtime state and personal configuration out of Git. The approved license is
Apache-2.0. Verify the authenticated personal GitHub destination with the user
before using a new destination. The confirmed destination is `Chibbs13/arogo`.
This project has no Axiom dependency or repository relationship.

Keep routine tests offline. Live smoke checks require an explicitly selected local
model and isolated temporary data. A proposal is not an agent: activation requires
an API decision from the user. Chat text and model output cannot grant permissions.

Voice uses one explicit offline Vosk model and browser voices with `localService=true`.
Never add a cloud speech fallback or call the agent model for speech. Routine tests
use synthetic audio/voices; report physical microphone/speaker checks separately.
