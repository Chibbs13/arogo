# Local model evaluation: `qwen3.5:9b-q4_K_M` against `qwen3:4b` (2026-12-22)

Code `d4e5d39` (main after PR #5), Ollama 0.40.22, RTX 4070 SUPER (12 GiB), 32 GiB RAM.
All inference local, $0, disposable data; nothing else used the GPU during the runs
(the real database recorded no runs in the window). Each model ran the existing
benchmark x3 and three predetermined live engineering-agent attempts, back to back.
Evidence: `.local/model-eval/` and `.local/workspaces/live/eval-*` (ignored).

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
