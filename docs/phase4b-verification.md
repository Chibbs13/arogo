# Phase 4B verification: deterministic local model selection

Verified on 2026-12-20, extending `f992874`. Design and limitations are recorded in
[architecture](architecture.md#phase-4b-deterministic-local-model-selection).

## Host

The host has one installed Ollama model, `qwen3:4b` (4.0B, Q4_K_M, 2.50 GB, tools,
thinking), on Ollama 0.40.22. It has 31.8 GB of RAM, which Arogo detects, and an RTX
4070 SUPER whose memory is not detected. No model was downloaded. Multi-model routing
is therefore verified only with controlled fixtures. The live measurements below
show real single-model execution, not routing between models.

## Automated checks

| Check | Result |
| --- | --- |
| Python suite, native Windows 3.12 | 180 passed |
| Python suite, WSL 3.14 | 180 passed |
| Ruff lint and format; `scripts/smoke_api.py` | Passed |
| TypeScript and ESLint; production build (WSL Node) | Passed |
| Browser suite, Windows Edge | 16 passed |
| Browser suite, Linux Chromium (WSL) | 16 passed |

`tests/test_routing.py` (17 tests) covers the following. Engine cases use a two-model
fixture provider; registry cases use mocked Ollama endpoints.

- **Assessment:** deterministic results with recorded signals. Plain long text and
  simple arithmetic stay simple. Proofs, code, multi-part requests, tools, nested
  schemas, large context and the agent floor raise the difficulty.
- **Selection:** the smallest suitable model for simple, moderate and complex work,
  with a specialty preference (a coding request picks the coder model). A
  single-model install uses that model and explains when no model is rated high
  enough.
- **Filters:** unavailable, tool-incompatible, insufficient-context and over-memory
  models are rejected with reasons. With no candidates left the result is
  `no_compatible_model`.
- **Precedence:** agent `allowed_models` restrictions apply, and profile mode ignores
  routing. An explicit selection is never substituted; if unavailable it fails with
  `model_unavailable`.
- **Escalation:**
  - It is limited to identifiable causes and happens at most once.
  - `tool_denied` and `output_limit` do not escalate, and explicit selections never do.
  - Capacity failures move to a larger-context model.
  - A malformed tool call escalates without executing anything; only a `denied`
    receipt is recorded.
  - A completed `add` call is not replayed when the next step escalates, and the
    larger model receives its result.
  - Persistent invalid output stops after exactly two model requests.
- **Records:** runs and history store the selection plus measured duration and
  preflight estimate.
- **Isolation:** tool schemas are identical across models, and the agent profile is
  unchanged by routing.
- **Registry:** discovery lists two local models and a cloud model marked unavailable
  (`spending_disabled`), with tiers inferred from parameters. A configured memory
  limit is reported. The selected model must exist; there is no fallback.
- **Operator API:** an explicit model outside the profile restriction gets 403, and
  an unknown model gets `unsupported_model`. Automatic mode for a restricted agent
  stays within its restriction, observed statistics accumulate, and refresh works.
- **Compatibility:** a legacy master stored without the new fields still upgrades;
  Arogo cannot propose disabled or inconsistent `allowed_models`.

Three existing migration tests now expect schema 5. The new browser test selects
Automatic, checks the Profile/Automatic/Always options and the local model list,
inspects a reply's run details (measured tokens, estimate, reason), and reloads.

## Live Ollama measurements (isolated data)

The real server process (`python -m arogo --model qwen3:4b`) ran against a temporary
database, with Automatic selected for Euclid (no tools), Tally (`add`) and Arogo.
The script is kept in ignored `.local/phase4b/live_routing.py`.

| Task | Difficulty (signals) | Selected model and reason | Calls | Tokens in/out (measured) | Preflight estimate | Inference time | Outcome |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Euclid: "who are you" | simple (none) | qwen3:4b, only compatible model | 1 | 46 / 254 | 1,420 | 4.8 s | succeeded |
| Euclid: prove even sum | moderate (proof +2) | qwen3:4b, only compatible model | 1 | 86 / 532 | 1,969 | 3.7 s | succeeded; correct proof |
| Euclid: plan, derive, compare, prove | complex (proof +2, 3 parts +2, planning +1) | qwen3:4b; no model rated complex, highest available used | 1 | 222 / 2,452 | 2,799 | 18.3 s | succeeded |
| Tally: add 1234 and 5678 | simple (tool-assisted +1) | qwen3:4b, only compatible model | 2 | 983 / 766 | 5,631 | 5.9 s | succeeded; `add` ran once, 6912 |
| Arogo: create Fern | moderate (tools +1, structured args +1) | qwen3:4b, only compatible model | 3 | 9,942 / 3,662 | 48,005 | 30.7 s | succeeded; pending proposal |

Each run made exactly the provider requests its task needed (an answer, a tool round
trip, or catalog then proposal then reply). Selection added no inference request.
No escalation occurred or was possible with one installed model. Measured CPU cost
of assessment plus selection was about 19 µs per run for eight fixture models.
These results do not show that automatic routing improves quality or speed; with
one model installed it cannot.

## Normal Windows startup

A consistent backup and row fingerprints of `data/arogo.sqlite3` were saved under
ignored `.local/phase4b`. The port-8000 app was stopped and restarted with
`scripts\start-windows.cmd`.

- The database migrated from schema 4 to 5. Every pre-existing row, including all
  three agent profiles, has an identical fingerprint. No preferences are set, so
  every agent remains on its profile model.
- `/health` is clean. `/models` lists `qwen3:4b` (inferred tier moderate) and the
  memory limit (31.8 GB, detected).
- Headless Edge loaded the UI with no page errors or failed requests. No messages
  were sent to the normal database.
