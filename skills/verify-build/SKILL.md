---
name: verify-build
description: Verify and debug changes to the agent platform. Use for bug investigation, implementation tests, regression checks, acceptance testing, security boundaries, release readiness, and evidence-backed completion claims.
---

# Verify build

## Engineering workflow

1. Read the request, repository instructions, relevant interfaces and current state. Identify the smallest observable success condition and what must remain unchanged.
2. For defects, reproduce the original symptom or explain precisely why reproduction is blocked. Trace the actual execution path. Form a testable hypothesis. Do not add speculative patches on top of each other.
3. Prefer a focused failing regression test before the fix when it is cheap and practical or requested. Otherwise use an appropriate existing verification method. Do not force unrelated test setup for a trivial edit or delete useful code to satisfy a ritual.
4. Implement the minimal behavior change; review the diff. Remove obsolete duplicate paths only when safe and supported by evidence.
5. Run the relevant focused checks and appropriate regression suite against the actual modified code. Read exit codes, failures and actual artifacts. If a check cannot run, report the blocker rather than treating it as pass.
6. Test affected integrated behavior through the public interface. Unit tests do not prove the UI, provider adapter, permissions or deployment works.
7. Record exact commands, results, limitations and unverified claims. Never claim production readiness or deployment success from mocks, old test reports, or model confidence.

If repeated repairs fail for the same symptom, stop adding patches, inspect the architecture and evidence, and propose the smallest confirmed correction. Do not autonomously redesign unrelated systems.

## Acceptance matrix

Select checks for the slice being implemented; do not execute costly real model calls on every change.

| Boundary | Required evidence |
| --- | --- |
| Engine | Fake model returns normal response and a tool call; loop terminates on final response and on limits. |
| Providers | Normalized responses, tool calls, unsupported model, timeout, unavailable provider, fallback, cancellation. |
| Agent creation | Master generates typed proposal; valid profile registers once; invalid or excessive grants are denied. |
| Isolation | Distinct bots have distinct private sessions; shared task access is explicit. |
| Budget | Reservation, reconciliation, cap and simultaneous requests; unknown cost does not become free. |
| Tools | Schema validation, allowlist, path control, secret redaction, approval, idempotency. |
| Prompt injection | External content cannot change instruction priority, authorize tools, reveal secrets, or trigger unintended writes. |
| Persistence | Migrations and state recovery; interrupted or ambiguous actions are not labeled successful or repeated blindly. |
| Routines | Due event fires once, duplicate event ignored, disabled routine stays quiet, cancellation and errors visible. |
| UI | Create two bots; send/switch chats; persisted messages; real task state; approve/deny; usable error, keyboard and responsive layout. |
| Skills | Valid metadata, required tools, unrelated requests do not trigger, baseline comparison, no unauthorized behavior. |

Use fake providers for CI and repeatable tests. Test an enabled real provider only with operator-authorized credentials and a bounded spend. Keep test data separate from real conversations. Never run tests that send real email, delete user files, deploy, or modify Axiom or Minecraft services unless specifically authorized.

## Verification project procedure

When the project lacks a usable way to exercise the application, derive one from existing scripts and tests. Document the exact launch command, readiness condition, isolated data directory, stable selectors or endpoint calls, assertions and teardown. Prefer existing Playwright or HTTP tests over a new browser system. Capture screenshots or logs for visual behavior, but check assertions and state rather than relying on a screenshot alone.

For performance, establish baseline, inputs and environment; repeat measurements and compare like with like. Do not report cost improvements without including input/output tokens, provider price/usage assumptions and failed/retried work.

## Review depth

Use one direct review for ordinary changes. Invoke optional adversarial review only for consequential security logic, state races, high-risk architectural choices, or stubborn failures. Set a time/model budget and require reproducible evidence; reject speculative findings. Do not require multi-model consensus for simple work. Do not let a review bot apply changes without authority.

## Completion record

Report what changed, checks run and their exact observed outcomes, remaining unverified behavior, and any choices made without explicit user guidance. If a test failed, say so. If a behavior was not tested, do not imply that it works.

## Source influences

- https://github.com/obra/superpowers/tree/main/skills/systematic-debugging
- https://github.com/obra/superpowers/tree/main/skills/verification-before-completion
- https://github.com/cursor/plugins/tree/main/pstack/skills/tdd
- https://github.com/cursor/plugins/tree/main/pstack/skills/create-verification-skill
- https://github.com/cursor/plugins/tree/main/pstack/skills/interrogate
