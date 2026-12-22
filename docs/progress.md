# Development progress

Phase 5A; Phase 5B is out of scope. `main` remains `ef1c229`.

## Phase 5A.2: Windows compatibility and isolated execution — verified/closed

Contract: retain ancestor handles, reparse/identity checks, exact gateway grants
and the single verified Linux/WSL backend. No unrestricted Windows fallback. Failed
verification must leave execution disabled with actionable guidance. Cancellation,
timeouts and restart preserve durable outcomes without replaying uncertain effects.

Acceptance: establish whether the three WinError 5 failures reproduce outside the
sandbox; run real Windows-to-WSL workloads, cancellation, limits, filesystem/network
isolation, authorization and restart recovery. Label mocks/skips/unverified checks.
No model inference, catalog expansion, main merge or Phase 5B is in this milestone.

- Preservation confirmed before changes: clean `phase5a`, commits `2568dee` and
  `f0f3b4f` pushed. GitHub's public branch API independently matched the full local
  head; [checkpoint CI](https://github.com/Chibbs13/arogo/actions/runs/50915620342)
  completed successfully. No implementation was reset or duplicated.
- Normal PowerShell evidence reviewed: `.local/phase5a/windows-milestone-native.txt`
  reports **73 passed, 1 skipped in 25.05 s** across all 74 targeted cases. All nine
  real isolation cases and the three previously failing filesystem cases passed.
- Sole skip: `test_native_tools.py::test_symlinks_cannot_escape_workspace`, identified
  by matching all 74 progress markers to pytest collection order. File-symlink
  creation was unavailable; the compact log omits the exact OS exception. This
  variant passed in WSL; native junction-policy and hardlink checks also passed.
- Diagnosis resolved for this checkout: WinError 5 on the profile ancestor and
  nested `Wsl/E_ACCESSDENIED` occur inside the sandbox, not normal PowerShell with
  the same source. No filesystem implementation correction or guard bypass is needed.
- Implemented after a failing regression: actionable unavailable-isolation guidance.
  Filesystem guards are unchanged; no Windows implementation defect is inferred.
- Strengthened real tests: observe a live cgroup child before cancellation; verify
  gateway denial/input/network/credential isolation; kill a driver and recover in
  a fresh process, retaining uncertainty without replay and observing kernel cleanup.
- Direct WSL: **74 passed in 15.61 s** with real isolation. Historical sandbox
  native result: **61 passed, 3 failed, 10 skipped in 3.28 s**; these are environment
  restrictions, not the normal-host result. Ruff/format/diff checks passed.
  Commands, provenance and detailed coverage are in `phase5a-verification.md`.
- Review: production diff is only diagnostic guidance; tests reuse the existing
  gateway/backend/store and test-owned processes. No new dependencies or services.
  Crash cleanup still relies on kernel deadlines; orphan staging cleanup is not added.
- Publication is separate from acceptance: four reviewed pending files must be
  committed/pushed to `phase5a`. The last staging attempt was denied creating
  `.git/index.lock`; no new commit/CI success is claimed. No model calls were needed.
- Exact next action: commit the four-file Phase 5A.2 checkpoint and push only
  `HEAD:phase5a`, then verify its remote hash/CI. Stop here; do not merge main or
  begin another milestone. Ignored logs/source-patch backups remain preserved.

## Previous milestone

Workspace policy hardening and the permanent engineering workflow are committed.
Historical full evidence: WSL **397 passed** with isolation/Time MCP; sandbox native
**385 passed, 3 failed, 9 skipped**. See `phase5a-verification.md` for precise scope,
regression-first evidence and limitations. Source-only recovery archives remain
ignored backups, not substitutes for Git checkpoints.

## Remaining release gates

Phase 5A.2 acceptance is closed. Full Phase 5A live Ollama acceptance, final full
regressions/browser checks and complete phase diff review remain open. Phase 5A is
not release-ready. Checkpoint all valid source
(including untracked files) on `phase5a`; do not merge or publish main before gates
pass. No paid inference or new dependencies are authorized by this milestone.
