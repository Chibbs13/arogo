# Permission simplification verification (2026-12-22)

Branch `permissions` from `main` `8e055b7`. Design and rationale:
[architecture.md](architecture.md#permission-simplification-operator-approved-2026-12-22).
All checks are offline. No model inference ran and no paid call was made.

## Order of evidence

1. `tests/test_permissions.py` (gateway decision table for every tool in the
   assembled application) was committed first and passed on unchanged code
   (`5c422f2`, 22 tests).
2. `operator_grants` was removed (`bdf7498`); the same 22 tests passed unchanged.
3. The prose-free digest tests were written first. The reworded-description test
   failed before the change (an existing grant was denied) and passed after
   (`0690c35`). One older test had used a guidance edit to stand in for a schema
   change; it now changes the input schema itself, which still invalidates the grant.
4. The startup isolation tests failed before the change (no startup check) and
   passed after (`f0bf076`).

## Results on the final branch

| Check | Result |
| --- | --- |
| Native Windows `python -m pytest -q` | 462 passed, 11 skipped |
| Native `ruff check .`, `ruff format --check .` | passed |
| WSL `.venv/bin/python -m pytest -q` | 463 passed, 10 skipped |
| WSL `AROGO_TEST_ISOLATION=1 pytest tests/test_execution.py` (real bubblewrap/cgroups) | 26 passed |
| `scripts/smoke_api.py` (real loopback Uvicorn process and restart) | PASS |
| Frontend `tsc --noEmit`, `eslint .`, `npm run build` (WSL) | passed |
| Windows Playwright, full suite | 30/30 passed |

The skips are the opt-in real-isolation tests (run separately above) and
platform-specific cases.

## Live and real-data checks

- **Startup isolation on Windows → WSL**, real probe, no stubs, disposable database:
  the application was ready after 0.05 s with execution disabled; the background
  check verified isolation 0.34 s after start.
- **Grant carry-forward on a copy of the real database:** its three agents hold no
  scoped tool grants, so startup rewrites nothing there. The carry-forward itself is
  covered by `test_startup_keeps_only_grants_for_the_identical_definition`: a grant
  for the identical definition is kept, one for an older definition stays stale, and
  a second start changes nothing further.
- **Grouped workspace UI** (browser test against the real backend): read-only
  workspace disables Write and Execute; unverified isolation disables Execute with its
  reason; one proposal carries exactly the five file grants; a second workspace keeps
  the first's scopes; revoking `file_edit` shows Write as "Partly: file_create".
  Screenshot: `.local/permissions/screenshots/workspace-access.png` (not tracked).

## Not verified

- WSL browser tests: WSL Chromium still needs the `libnspr4` system package.
- A live model using the grouped grant: the gateway decisions are the same per-tool
  grants already exercised by the Phase 5A live acceptance.
