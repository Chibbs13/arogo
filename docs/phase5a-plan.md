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

Resume checkpoint (2026-12-21): milestones 1 and 4–6 are implemented and tested;
filesystem/memory pass in WSL, and real isolated execution passes in WSL. Native
Windows filesystem and its WSL bridge still require normal-PowerShell verification
outside this session's restrictions. Full browser/HTTP restart and operator approval
paths are tested. Live local memory, MCP, minimal specialist creation/approval and
independent specialist tool use are verified; the complete live benchmark remains
pending. No Phase 5A commit/publication is claimed. See `phase5a-verification.md` for
exact results, unsuccessful attempts and completion gates.
