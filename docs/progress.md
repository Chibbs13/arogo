# Development progress

Phase 5A; Phase 5B is out of scope. Published baseline: `ef1c229`.

## Current milestone: workspace permission policy

Contract: the same protected-component policy applies to relative tool paths,
workspace roots and canonical targets. Deny unsafe approval without persistence;
deny previously stored unsafe scopes before reads or writes. Preserve the shared
gateway, exact grants, receipts, identity checks and platform link protections.

Acceptance: regression tests cover protected roots/ancestors, aliases to protected
targets, legacy resources, normal workspaces and explicit link-test availability.
Revoked/stale grants must remain fail-closed. No live inference is required.

- Workflow: `AGENTS.md` now defines contract/test/security-first milestones and gates.
- Preservation: 33 tracked modifications and 27 untracked Phase 5A files existed at
  entry; no files discarded. `main` still points to `ef1c229`; no staged changes.
- Checkpoint blocker: `git switch -c phase5a` failed because `.git` is read-only in
  this sandbox. Operator was asked to create the branch in normal PowerShell.
- Red evidence: new policy regressions failed 19/26 before the fix on both WSL and
  native Windows. Only disposable directories/SQLite were used.
- Focused green: WSL policy/native/grant tests 62 passed; native final policy/grant/
  API tests 47 passed, including real directory junctions. The full WSL run caught
  a changed error message; the existing actionable guidance was restored.
- Implementation: one root validator reuses relative-path policy at admission and
  canonical/access checks. Added `.azure`/`.gnupg` to the shared protection set.
  Stale-grant chat recovery is tested; file symlink limitations are explicit skips.
- Final milestone: WSL full suite **397 passed** with real isolation/Time MCP;
  native **385 passed, 3 failed, 9 skipped**. The same three ancestor-handle access
  failures remain open. Ruff/format, frontend TypeScript/ESLint and real HTTP/process
  restart smoke passed (both Python environments). See `phase5a-verification.md`.
- Checkpoint: no Git commit; metadata writes remain blocked. A source-only recovery
  archive under ignored `.local/phase5a/checkpoints/` preserves pending source and
  tracked patch; this is a backup, not a commit or release. No runtime data included.
- Exact next action: in normal PowerShell create/switch to `phase5a`, commit workflow
  docs, then checkpoint the preserved tool infrastructure/policy changes (including
  untracked source). Run the native suite outside the sandbox and investigate any
  remaining failures before taking on the next implementation milestone.

## Remaining release gates

Normal Windows filesystem/WSL-bridge verification, full live Ollama acceptance,
crash cleanup/recovery evidence, final full regressions/browser checks and complete
diff review remain open. Phase 5A is not release-ready. Checkpoint all valid source
(including untracked files) on `phase5a`; do not merge or publish main before gates
pass. No paid inference or new dependencies are authorized by this milestone.
