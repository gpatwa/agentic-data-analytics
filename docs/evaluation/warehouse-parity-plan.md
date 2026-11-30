# Plan: the DuckDB evidence, repeated on Databricks and then Snowflake

Status: a plan only (2026-11-29). Nothing here has been run and nothing in it is approved. The DuckDB-complete approval (`duckdb_warehouse_complete`) lifts the pause in principle and says in terms that it approves no Databricks or Snowflake step. Every live step below needs its own approval from the owner, with the exact statements shown first, as for the earlier loads. Until then this is text.

## What we want to be able to say at the end

For each warehouse: the same questions, over the same data, through the same governed path, give the same numbers as the independent answer keys and as DuckDB, with zero wrong numbers, and every difference between engines is written down. Not "supported": the landing page and the program file say what was shown, per warehouse, and no more.

## Order and why

1. **Databricks first.** Data and views from the earlier approved loads already exist on the validation workspace (see "What exists"), so the first pass is cheap. Snowflake has nothing loaded for these datasets.
2. **Snowflake second**, only after Databricks is finished or the owner reorders. The standing rule is one warehouse proven at a time.

## What exists today (from the repository, not re-checked live)

| | Databricks (workspace `dbc-b8672746-8e43`, catalog `dev`) | Snowflake (the owner's sandbox account) |
|---|---|---|
| Data | Synthetic food-delivery tiers S and M, Online Retail II (1,067,371 rows, real data, CC BY 4.0), loaded in earlier approved runs; `orders_current` and `orders_usd_gross` views created | The sandboxes used for the connector runs were torn down; nothing loaded for these datasets |
| Not there | `orders_clean` (dry-run text only), the Olist tables and view | Everything above |
| Connector, setup, a governed question | Verified live on a sandbox with synthetic data (earlier approvals) | Verified live on a sandbox with synthetic data (earlier approvals) |
| Real-model use | One call, draft run (`gpt-6-luna`) | None |

Checks to make before relying on any row: the workspace is still reachable, the loaded tables still match their recorded counts, the old Databricks token item and the disabled Azure subscription do not affect it.

## Phases (the same for each warehouse)

**P0. Prerequisites, offline.** Read-only identity design already exists (OAuth service principal with Unity Catalog grants; key-pair identity on a role limited to the named tables). Confirm what must be created and write the exact statements as text. Decide, with the owner, where Olist goes: its licence is reported non-commercial, so the default is **Olist stays DuckDB-local** and is not loaded into a cloud account unless the licence is checked.

**P1. Data parity.** Load or confirm the synthetic and Retail tables. The loader's own verification compares every count and sum with the answer key; run it before anything else. The keys are computed in plain Python from the data, so they are engine-independent. A mismatch here is a loading problem, not a product finding.

**P2. Views and contracts.** Create the views the contracts read: `orders_clean` (statements exist as dry-run text and were checked on DuckDB against the key) and the Retail table as loaded. A contract is certified for one engine and catalog; the DuckDB certification does **not** carry over. Each warehouse needs its own certification decision by the owner, on a per-definition reading this time (the domain-expert advice in `docs/evaluation/contract-review-*.md` is input, not certification).

**P3. Replay, no model spend.** The product's prompt is built from the certified vocabulary and the question. If the contract ids and vocabulary are identical, the prompt is identical, and the recorded real-model replies (`reference_stack/e2e_recorded/live_claude_sonnet_5_5/`) can be replayed. That tests only what changes with the engine: compilation, cost estimation, execution, types. First check that the prompt really is byte-identical; if it is not, the recorded replies do not apply and this phase says so. Build needed: the harness (`e2e_duckdb.Env`) takes a DuckDB gateway today; it needs a gateway factory so the same cases run on the engine's gateway. That is code and tests, offline.

**P4. Compare, case by case.** For every case and setup (A to E, paraphrases included), compare the status with DuckDB and the number with the key. Write down each difference with its cause. Where engines can legitimately differ, check on purpose:
- decimal and rounding (ratio metrics use `SUM(x) * 1.0 / NULLIF(COUNT(DISTINCT y), 0)`), integer division, `DISTINCT` counts;
- time zones and timestamp types (`order_local_ts`, month boundaries);
- string case and trailing-space rules (the profiled value lists; Snowflake is case-sensitive and upper-cases unquoted identifiers);
- NULL handling in filters and ordering, and `NOT IN` with NULLs;
- the cost estimate: DuckDB has none that matches; the cost bounds (run budget 10,000, statement limit 1,000,000) were sized for it, and per-connection bounds are still an owner decision (`owner-decisions.md`).

**P5. Live model, only if P3 and P4 are clean.** A real-model run on the warehouse is a separate approval, with a token estimate first and the owner's go-ahead (the standing rule since the API cost complaint). Prefer the subscription-agent route; the API only if the owner says so. Expect to need it only for the cases where the prompt differs.

**P6. Pilot with people.** The planted-wrong-reading pilot (kit in `docs/evaluation/pilot-kit/`) does not depend on the engine and is not repeated per warehouse. It gates S6 for everyone.

**P7. Write-up and claims.** One results doc per warehouse in the DuckDB format, a program-file record in the owner's words, and the landing page updated to the observed state only (the page already says DuckDB is first and the others are verified on sandboxes).

## Approvals this plan will ask for, each with its statements shown first

Databricks: (1) confirm existing tables read-only; (2) create `orders_clean` in the dev schema; (3) run the case set through the read-only service principal (read statements only); (4) later, a live-model run, with a token estimate. Snowflake: (1) the owner's own Snowsight setup script (the account has no CLI path used so far), (2) loads of the synthetic and Retail data with row counts, (3) views, (4) the case set read-only, (5) a live-model run. Nothing is granted, loaded or deleted without the owner saying so; clean-up is a manual step on request.

## Exit criteria per warehouse

Zero wrong numbers across setups A to E and the paraphrases; every case's status equal to DuckDB's or the difference explained; data counts equal the keys; contracts certified for this engine by the owner; results doc written. A shortfall is reported, not smoothed over, and does not block the other warehouse unless the owner says so.

## Not in this plan

Tier L and XL scale loads (generation does not fit the laptop), serving any contract in an environment, enabling S6, and the Azure deployment (the subscription is disabled).

## Open questions for the owner

1. Databricks first, as proposed, or Snowflake?
2. Olist on the cloud warehouses: skip it (proposed) or check the licence first?
3. Cost bounds for million-row tables on a real warehouse (the value is yours).
4. Who certifies each engine's contracts, and on what reading (per definition, with the domain-expert advice as input).
