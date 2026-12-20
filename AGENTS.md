# Arogo

Build an original, local-first platform where persistent agents share one engine.
Prefer small, deterministic implementations; use inference only for language and judgment.

Start with `skills/platform-build/SKILL.md`. Load companion skills only as needed:

- `agent-runtime`: engine, providers, persistence, tools, permissions and budgets.
- `agent-architect`: master agent, agent design and delegation.
- `author-skills`: skill creation, sourcing and evaluation.
- `build-chat-ui`: messaging interface and interaction design.
- `verify-build`: tests, debugging, review and evidence for completion claims.

Current scope is Phase 2: the shared engine, local inference, master proposals and
approved agent creation. Do not begin Phase 3 without a request. Keep provider logic behind the shared contract;
deny unknown capabilities and permissions. Never silently select a paid provider.

Use `src/arogo` and `tests`. Run `.venv/bin/python -m pytest -q` (Windows:
`.venv\\Scripts\\python.exe -m pytest -q`) and the configured Ruff checks.
Document significant decisions in `docs/architecture.md` and actual verification
in `docs/verification.md`. Review staged changes before committing; keep secrets,
runtime state and personal configuration out of Git. The approved license is
Apache-2.0. Verify the authenticated personal GitHub destination with the user
before publishing. This project has no Axiom dependency or repository relationship.

Keep routine tests offline. Live smoke checks require an explicitly selected local
model and isolated temporary data. A proposal is not an agent: activation requires
an API decision from the user. Chat text and model output cannot grant permissions.
