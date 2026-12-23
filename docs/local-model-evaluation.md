# Local model evaluation: `qwen3.5:9b-q4_K_M` against `qwen3:4b` (2026-12-22)

Code `d4e5d39` (main after PR #5), Ollama 0.40.22, RTX 4070 SUPER (12 GiB), 32 GiB RAM.
All inference local, $0, disposable data; nothing else used the GPU during the runs
(the real database recorded no runs in the window). Each model ran the existing
benchmark x3 and three predetermined live engineering-agent attempts, back to back.
Evidence: `.local/model-eval/` and `.local/workspaces/live/eval-*` (ignored).

> **Superseded the same day** by the re-evaluation at the end: the creation failure was
> a transmission defect plus the reasoning setting, not the model's schema handling.

## Compatibility

`qwen3.5:9b-q4_K_M` (9.0B, Q4_K_M, family `qwen35`) verifies with the unchanged Ollama
adapter: chat, tools and thinking advertised, context 262,144 (Arogo caps every model at
32,768). It advertises `think=false`, so the adapter turns thinking off, as documented
for any model that offers it; `qwen3:4b` offers only `true` and always reasons. This
policy was not changed. Loaded size at 32K: 6.6 GB, fully on the GPU (`qwen3:4b`: 7.6 GB).

## Results

| | `qwen3.5:9b-q4_K_M` | `qwen3:4b` |
|---|---|---|
| Benchmark task passes | 36/42 (36/39 run; `specialist_independent_use` not reached) | 31/42 |
| Benchmark model / tool calls | 144 / 112 | 103 / 64 |
| Benchmark input / output tokens | 432,282 / 22,984 | 324,220 / 152,190 |
| Benchmark duration | 353 s | 1,340 s |
| Output tokens per second of run time (approx.) | 65 | 114 |
| Live demonstration (3 predetermined attempts) | 0/3 (all at step 1) | 2/3 |
| Peak GPU memory used (whole card) | 9.3 GiB | 9.5 GiB |
| Lowest free system RAM | 4.9 GiB | 3.8 GiB |
| Paid calls | 0 | 0 |

Benchmark per task: the 9B model passed every tool task 3/3, including `find_and_read`,
`create_and_edit`, `multi_file_repair` and `verified_repair`, which `qwen3:4b` failed
(1/3, 0/3 output limit, 0/3, 0/3). It failed `dynamic_specialist` 0/3, so the dependent
`specialist_independent_use` did not run; `qwen3:4b` passed both 3/3. It answers with far
fewer output tokens because it does not reason; it reads more input because it makes
more tool calls.

Live: every 9B attempt failed at agent creation. The master sends `create_agent` with
`config` as a JSON-encoded string instead of an object; the gateway rejects it
(`Invalid tool arguments ... config: model_type`) and the model repeats the same call
until its step limit, so no proposal appears. `dynamic_specialist` fails the same way.
`qwen3:4b` attempt 1 failed at the resume step (an assertion received no value, as in
an earlier run); attempts 2 and 3 passed in 4.5 and 5.4 minutes (13 and 17 calls,
94k/25k and 159k/28k tokens).

## Decision

Not adopted as the default. The 9B model is markedly better and faster on the tool
tasks, within the hardware, but it cannot create agents through the existing schema, so
step 1 of the engineering-agent milestone fails every time. No workaround was added
(accepting a stringified `config` would loosen the creation schema). `qwen3:4b` stays
the default; the 9B model remains installed, and Arogo offers every installed local
model (after a restart) unless the operator allow-list `AROGO_OLLAMA_MODELS` narrows
them, so agents can still be set to it in their settings.

The rejection message names the pydantic error type (`model_type`), not the expected
shape ("config must be an object"); a clearer message is a general, model-independent
change, not made here.

# Re-evaluation: root cause, reasoning, new default (2026-12-22)

Evidence: `.local/model-eval/{reasoning,forge,live2,live3-reasoning-on,final}` and
`.local/workspaces/live/{typed,final}-9b-*` (ignored). Every attempt started its own
`ollama serve`, so each was a fresh session. $0, local, disposable data.

## Why creation failed

1. **Transmission.** The schema reached the model, but `config` was a bare `$ref`.
   Qwen3.5 writes arguments as untyped XML text and Ollama 0.40.22 converts them by the
   property's own `type`, which was missing. The raw model output was a correct object;
   Ollama returned it as a string, with reasoning on or off. The adapter now sends
   `type: object` beside the `$ref`. The approved schema, its digest and strict validation
   are unchanged; a stringified `config` is still refused.
2. **Reasoning off.** With that fixed, the model often never calls `create_agent`: it
   writes the proposal as prose and says it is pending.

## Reasoning off against on (temperature 0, code `b19bb81`)

| | Off | On |
|---|---|---|
| Two scripted creations x5 sessions | 10/10 | 10/10 |
| Eight different creation requests | 2/8 | 8/8 |
| Live demonstration, 5 predetermined attempts, 5/5 required | **0/5** (step 1) | **5/5** |
| Peak GPU memory (whole card) | 9.1 GiB | 9.0 GiB |
| Peak GPU temperature / power | 74 C / 202 W | 78 C / 200 W |
| Lowest free system RAM | 8.2 GiB | 6.7 GiB |

Order matters for reading this. The scripted creations ran first and tied, so the live
set first ran with reasoning off and failed; the eight requests and the second live set
were then fixed and run. Each passing live attempt took about 2.5 minutes, 20 model
calls and 101k/8k tokens. An earlier launch of the live set stopped before reaching the
application because the test runner called the wrong shell; it is not a model result.

## Decision

`qwen3.5:9b-q4_K_M` is the default. Reasoning stays on for this model only
(`REASONING_MODELS` in `ollama.py`); the policy for all other models is unchanged.

Final check on the committed default (`aac1161`), with no test override:

- Benchmark x3: **42/42**, 118 model / 91 tool calls, 216,874 / 28,254 tokens, 414 s
  (earlier the same day: 36/42 for this model without the fixes, 31/42 for `qwen3:4b`).
- One more live demonstration: PASS, 155 s, 20 calls.
- Peak GPU 9.0 GiB, 77 C, 197 W; lowest free RAM 4.2 GiB while the WSL suite also ran.
- Windows 520 passed / 15 skipped; WSL 523 / 12; browser 31/31; Ruff, tsc, ESLint clean.
- The app starts on a copy of the real database: only the master's model and the model
  its instructions name change. Specialists keep the model they were approved with.

Limits: at temperature 0 the attempts are nearly identical, so 5/5 shows the flow
repeats, not that it generalizes to other tasks. One Ollama version and one machine.
