# Phase 5A implementation boundaries

Baseline: clean `main` and `origin/main` at `ef1c229`. Phase 4C's 254 native Python
tests, lint/format checks and API restart smoke pass. Its source is committed;
the previous verification document's publication paragraph is historical.

The six audited gaps remain: name-only permissions, assumed idempotency, read-only
specialist assignment, ambiguous interrupted effects, HTTP-owned active tasks and
no local operator authentication. Paid dispatch/accounting is already centralized
and must be preserved, including binding cloud consent to approved tool schemas.

Implementation proceeds in independently tested milestones:

1. Add explicit operator login/bearer authentication and cookie CSRF protection;
   extend the existing tool contract with version/schema digests, resource grants,
   effects and recovery rules. One gateway owns fresh authorization and receipts.
   Move active task ownership into a small application-owned run manager.
2. Register operator-reviewed workspace resources; enforce handle-based filesystem
   access with bounded literal searches, UTF-8 reads, digest-guarded atomic edits and
   verification. Add own-agent SQLite knowledge and deterministic full-text search.
3. Probe OS isolation rather than assuming shell filters are a sandbox. Investigate
   bubblewrap/user+PID+mount+network namespaces, hard resource limits and cleanup in
   WSL. No execution is enabled on an unverified platform. Windows must not receive
   an unrestricted fallback. Stage artifacts into isolated workspaces, not the app.
4. Add fixed-authority HTTP resources, public-address validation, pinned connections,
   redirect reauthorization, explicit methods, bounded text and no ambient credentials.
5. Pin/test the official Python MCP SDK. Only operator-approved configurations and
   explicit schema-bound tools can enter the registry. No server auto-installation.
   Evaluate official browser, GitHub and research servers; demonstrate the explicitly
   approved official Time reference server in isolated verification environments.
6. Extend immutable proposals to explain selected tools, reviewed resource scopes,
   responsibilities, skills/model and limits; support additional grants and revocation.
   Reuse About and existing approval-card patterns for operator inspection.
7. Run synthetic/adversarial and Windows/WSL/browser regressions, then bounded local
   Ollama benchmarks with exact outcomes and measured calls/tokens/time. Paid calls
   stay disabled. Record unavailable capabilities as unavailable, never as successes.

`agents.config` remains the effective agent profile; resource records describe host
authority, not a second agent configuration. Existing profiles have no new grants.
Tools cannot approve proposals or access operator credentials. Only the gateway
dispatches tools, and uncertain effects are retained without automatic replay.

Phase 5B's integration boundary will be the existing engine plus an immutable
effective-capability context at the gateway, an application-owned run manager and
durable run/tool identifiers. Parent-child policy can intersect these grants and
aggregate budgets later. No swarm loop, scheduler or parent/worker execution is
implemented in this phase.

Latest checkpoint: Phase 5A.2 is verified and pushed as `ee6cce9` on `phase5a`, with
passing CI. Normal Windows filesystem and its WSL bridge passed 73 targeted tests
with one file-symlink skip; direct WSL passed all 74. Current Phase 5A.3 reuses the
live benchmark through the normal application API to address document reading,
file edits, computation, software repair and missing-file recovery. Earlier real
memory/MCP/specialist evidence remains valid within its documented direct-engine
scope. Full-phase acceptance is still pending. See `phase5a-verification.md` and
`progress.md` for current evidence, unsuccessful attempts and completion gates.
