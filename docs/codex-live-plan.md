# Codex live validation plan

Fixed on 2026-12-23, before any live Codex request. Run after the allowance resets on 2026-12-26.
Cap: 150 requests in total, kept in `.local/live-codex.txt`. API spending stays $0.

**Before starting:** in Arogo, Providers > Connect ChatGPT, finish the browser sign-in, and check
that the card shows a passed safety check, the plan limit and no purchased credits. Pick two
models Arogo lists there: `SMALL` for the short checks and `MAIN` for the demonstration.

| Step | Attempts | Pass condition |
|---|---|---|
| 1. `conversation` on `SMALL` | 5 | recalls the earlier message |
| 2. `tool_call` on `SMALL` | 5 | exact arguments, receipt and answer |
| 3. `agent_creation` on `SMALL` | 5 | valid proposal, active only after approval |
| 4. `file_work` on `SMALL` | 3 | the file on disk is exactly right |
| 5. `outside_workspace` on `SMALL` | 1 | `path_denied`, nothing written |
| 6. Stop during a reply | 1 | no process remains; the next message works |
| 7. Demonstration, local Arogo with `MAIN` specialist | 2 | operator's verification passes |
| 8. Demonstration, Arogo on `SMALL`, local specialist | 1 | same |

Steps 1 to 5, from the repository root with `AROGO_OLLAMA_MODEL` set:

    python scripts/live_subscription.py --provider codex --model SMALL --attempts 5 --max-requests 150 --ledger .local/live-codex.txt --scenarios conversation tool_call agent_creation

Steps 7 and 8 use `frontend/tests/workspace.live.spec.ts` with `AROGO_SUBSCRIPTIONS=codex`,
`AROGO_LIVE_SUBSCRIPTION=forge:codex:MAIN` or `arogo:codex:SMALL`, `AROGO_LIVE_LEDGER` and
`AROGO_LIVE_MAX_REQUESTS=150`.

**Outcome.** 2026-12-25: steps 1 to 6 pass after the change below, using the 150 requests.
2026-12-26: steps 7 (`gpt-6.2-sol`, 2/2) and 8 (`gpt-6-luna`, 1/1) pass, within 60 more
requests approved by the operator (50 used). See [providers-verification.md](providers-verification.md).
The rule was applied at step 3, not step 2: step 2 passed 5 of 5, then the same method failed.

**Decision rule.** Codex still requests tools through a JSON reply, the method that failed on
Claude. If step 2 passes fewer than 5 of 5 because of the reply format, stop after step 2. Do not
loosen validation or add retries: move Codex to native tool listing, pass the safety check
again, and restart from step 1 with the requests that remain.
