---
name: build-chat-ui
description: Design and implement the original messaging-first agent platform frontend. Use for chat, persistent bot identities, character animations, agent creation flows, activity, settings, approvals, desktop packaging, and accessibility.
---

# Build chat UI

## Experience

Every agent is a persistent conversational teammate, including the master. The app should behave like a messaging application with automation capabilities, not a control-center dashboard. Take inspiration from Eggbot's simplicity but create original layout, branding, icons and characters. Do not copy Grok Bot's proprietary UI or assets.

Build a functional responsive web UI with React and TypeScript first. Use the same frontend for desktop packaging once local backend access and security work. Avoid separate native, web and mobile implementations in the initial slice.

## Main views

- **Messages/team:** list bots by identity, last message and real status. Select a conversation, create a new chat via the master, or access a bot's profile. Make the master obvious without a separate management application.
- **Chat:** message history, composer, attachments only when supported, status/typing, streaming text where the backend supports it, cancel/retry, and inline structured results.
- **Bot profile:** one job, capabilities, model policy, skills, routine settings and the currently granted permissions. Show requested versus effective authority.
- **Activity and approvals:** display pending tasks, concise tool receipts, routine outcomes, errors and costs. Put approvals in the relevant conversation; provide approve, deny and cancel actions with an explanation of scope and consequences.

Keep settings, skills and task logs discoverable without overwhelming the main chat. Use progressive disclosure rather than decorative dashboards or counters that provide no decision value.

## Character system

Use an original small set of character assets. Associate a stable avatar with each agent ID. Start with static avatars plus simple animation if assets are available; add idle, working and waiting states only when driven by observable backend state. Do not fake model activity, success, or spending.

Choose clear typography, comfortable spacing, consistent components, an accessible palette, and restrained visual detail. Support keyboard navigation, readable contrast, focus states, reduced motion, scrolling, responsive screens and touch targets. Never use decorative emoji as a substitute for a deliberate original character system.

## Implementation

- Define frontend types from the verified backend contract. Use one shared conversation component for the master and all specialists. Use agent IDs, not names, for identity.
- Backend owns messages, task state, authorization and usage. Avoid duplicate frontend stores that disagree with persistence. Use stable event IDs and reconcile stream interruptions or reconnects.
- Show actual response, pending, failed, cancelled and retry states. Never show an agent as created until the backend returns a registered ID.
- Do not expose private API keys or provider secrets to the browser or bundled frontend. Authenticate local API access and restrict origins; do not expose a privileged local service on the network by default.
- Initiate consequential actions through the runtime's authorization flow. Show the exact requested action, destination and cost or risk; approval is explicit and does not expand unrelated bot permissions.
- Prefer simple components and established interaction patterns. Use Vercel React guidance only for relevant performance work; do not import every optimization as a universal requirement.

## Slice acceptance

1. Launch an isolated app instance and display the configured master.
2. Ask it to create a named bot; show the proposal, missing permission and actual registered result as appropriate.
3. Open the new bot's chat, send a message and receive a result from the real runtime (using a fake provider in repeatable tests).
4. Create another bot, switch between them, restart and confirm distinct histories and profiles.
5. Trigger a permitted action and a denied/approval-required action. Confirm the UI does not report an unexecuted action as success.
6. Verify cancellation, provider unavailability, loading/error states, keyboard access, resizing and real screenshots. Fix clipping and unusable interactions.

Load verify-build for evidence. Do not add decorative features until the basic create-and-chat flow passes. Test desktop packaging separately; do not claim a native build works from a browser-only test.

## References

- Public product inspiration: https://grok.com/marketplace/bots/dr-eggbot-v2
- Optional React reference: https://github.com/vercel-labs/agent-skills/tree/main/skills/react-best-practices

These sources provide design and engineering ideas, not a license to reproduce an existing app's proprietary assets.
