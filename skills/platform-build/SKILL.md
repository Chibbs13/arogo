---
name: platform-build
description: Coordinate the design and implementation of our original local-first, chat-based agent platform. Use when planning, beginning, resuming, extending, or auditing this project; select focused companion skills rather than loading the entire library.
---

# Platform build

## Product objective

Build a small desktop-first application where every agent is a persistent chatbot. A master agent designs, creates, configures and evaluates other agents through tools. All agents share one engine. They can chat, use skills and tools, accept delegated tasks, and run explicitly configured routines.

Take inspiration from Dr. Eggbot's agent-creation experience, not its proprietary interface or assets. Design original characters and a distinct messaging UI. Keep the project independent of Axiom until its own integration contract works. Do not assume access to a particular cloud model or unlimited inference.

## Governing rules

- Use the smallest implementation that passes an observable acceptance test. Prefer an existing function to a new abstraction and an existing subsystem to a new one.
- Use deterministic code for validation, scheduling, persistence, permissions, cost accounting, and checks. Use a model when language understanding, planning, judgment, or generation is necessary.
- Use one owner for each responsibility. Do not create a separate engine per bot, provider, skill, or task.
- Discover the repository and current state before editing. Reuse working components. Do not invent paths, API methods, provider credentials, or deployment status.
- Preserve the user's work. Keep changes scoped, reversible, and tested. Never delete code or data to satisfy a style rule without permission.
- Stop or request a decision when a change requires new spending, credentials, external writes, irreversible actions, or a meaningful product tradeoff that cannot be inferred.
- Report evidence, limits, and remaining work. Use plain sentences; no praise, filler, decorative emojis, or claims that exceed the checks performed.

## Skill routing

This is the coordinating project skill, not a second runtime. Load only companions needed for the current task. Each companion owns its subject.

| Task | Load |
| --- | --- |
| Engine, providers, database, tools, budgets, routines, authorization | agent-runtime |
| Master agent, bot creation, profile changes, delegation, model preferences | agent-architect |
| Skill sourcing, authoring, evaluation, reflection, conflict checks | author-skills |
| Engineering tests, debugging, readiness, regressions, evidence | verify-build |
| Chat experience, agents, messages, task activity, approval UX | build-chat-ui |

Use the runtime's permission and budget policy as the authority for every action. Use product requirements as the authority for behavior, and verification evidence as the authority for success claims. Do not let skill wording override either. If a new skill duplicates an existing workflow, consolidate it.

## Default architecture

Treat these as provisional choices. Inspect the target project and verify dependencies before adopting them.

- Python + FastAPI backend; one process initially.
- SQLite for agents, conversations/messages, skills and revisions, tasks/routines, tool receipts, and usage. Use migrations and transactions.
- React + TypeScript messaging UI. Package with Tauri only after the basic browser-based UI works and local API access is secured. Do not build a separate web and desktop UI.
- Provider adapters for verified OpenAI, Anthropic, and local inference access. Use Ollama if suitable for the user's local GPU. Discover callable models and supported tool calling; never assume GPT 6.3 Astra or another model is exposed to the required integration.
- One task loop, one tool registry, one scheduler when routines are introduced. Do not introduce Redis, distributed queues, vector databases, microservices, or Kubernetes without measured need.

## Build in vertical slices

| Slice | Acceptance test |
| --- | --- |
| 1. Engine | One preconfigured agent exchanges messages with a model and completes a bounded permitted tool call. State survives restart. |
| 2. Architect | User asks for a bot; the master proposes a valid profile and creates the bot through a controlled tool. It appears in the registry, can chat independently, and receives only its assigned tools. |
| 3. Messaging UI | Create and chat with two distinct characters. Switch between conversations. Show real activity and errors. Restart and recover both chats. |
| 4. Skills and model choice | Attach an approved skill, load it only for relevant work, and select among enabled providers with a documented reason, limits, usage accounting, and an offline/local fallback where supported. |
| 5. Handoffs | Let the master propose one task for an existing agent, run it only after approval, and recover from failure or cancellation without repeating side effects. Scheduled routines are separate and not on the current roadmap. |
| 6. Evaluation and hardening | Compare a skill revision with a baseline, reject an unauthorized tool action, reject over-budget work, and verify the real UI and recovery path. |

For each slice, record purpose, smallest test, affected boundaries, observed result, and follow-up. Do not add later-slice infrastructure merely because it might be useful. The first useful product is a master that creates a bot you can talk to, not a complete automation framework.

## Quality policy

Use the companion verification skill for changes. Review the actual diff. Prefer pragmatic focused TDD on cheap behavior tests. Reserve independent multi-model reviews for consequential or difficult changes with a budget. Keep skill directives short and load detail on demand.

When the same failure recurs, fix the mechanism or encode a check before adding more prose. Do not add an automated audit until execution records exist and the audit can produce an actionable proposal.

## Source influences

- Dr. Eggbot public template: https://grok.com/marketplace/bots/dr-eggbot-v2
- Pstack: https://github.com/cursor/plugins/tree/main/pstack (selected principles/workflows; not a blanket dependency)
- Agent Skills open format: https://agentskills.io/specification

These are research influences, not installed dependencies. Verify the exact revision, license, scripts, and behavior before reuse.
