# Original character system

The robot drawings, wordmark, interface layout and CSS in this directory were
created for Arogo. They are licensed under the repository's approved Apache-2.0
license. No Dr. Eggbot/Grok artwork, fonts, interface assets or implementation
were copied. There are no remote image services or generated per-agent artworks.

`src/Robot.tsx` defines the original SVG geometry and the **v1** appearance recipe.
A stable backend agent ID deterministically selects a muted shell palette, head
shape, antenna and eyes. Arogo has a fixed primary character. Theme changes select
paired light/dark shell colors without changing the character's geometry. Agents
can share individual features; the recipe composes those features into characters,
and the agent's name remains the authoritative accessible label.

No appearance records are maintained in browser storage or a second database.
An ID survives restart in SQLite, so its v1 appearance does too. Keep the v1 recipe
stable when extending this system. A future appearance editor would need an explicit
backend configuration contract rather than a competing frontend identity store.

Phase 3.1 keeps v1 identity-to-feature assignments and strengthens the paired shell
colors, ear silhouettes, eyebrows and expressions. Existing agent IDs and names
are preserved. The standalone sidebar icon was removed; the wordmark remains.

Idle eyes blink quietly. The antenna/head move only while a real request is pending
or persisted run status is running. An error expression follows a real failure or
unavailable model. A pending approval is idle, not fabricated model activity.
`prefers-reduced-motion` disables all animations. Drawings contain no external
resources, user-controlled SVG markup or inference-generated artwork.

System fonts are used and are not bundled. The build preserves supplied runtime
dependency license texts in `web/assets/third-party-notices.txt`; the application's
own artwork remains covered by the root LICENSE and NOTICE.
