# Analytical coverage: execution plan for worker sessions

Status: **Plan, 2026-12-09; owner decisions recorded the same day** (program file: `analytical_coverage_execution`, `standard_sql_w2b_function_list`, `standard_sql_j1b_self_joins_recursion`, `evaluation_readiness_bar`, `restricted_ids_as_partition_keys`, `list_answers_policy`). Written on the owner's instruction: "Create a complete plan to address all of them and let's get executed by lower models". It covers every gap in `docs/design/ANALYTICAL_COVERAGE_DESIGN.md` and `docs/design/ANALYTICS_EXPECTATIONS_RESEARCH.md`.
- Each work package (WP) below is a self-contained brief for a worker session: Sonnet 5.5 by default, Haiku 5.5 where marked.
- An Opus session coordinates: it starts the workers, reviews each result against its acceptance list, and reports to the owner.
- **Human gates stay with the owner.** A WP marked GATED starts only after the owner's words are recorded in `docs/execution/enterprise-analytics/agentic-data-stack-program.yaml`.

## Rules every worker follows

Paste these with each brief.

1. **Read first:** `CLAUDE.md`, then this plan's WP section, then the files the WP names. Run `git status -sb` and work only on the branch named in the brief.
2. **DuckDB only.** No Databricks, Snowflake, Azure, live warehouse or live-model run unless the brief says so and the owner approved it.
3. **Leave the human gates alone.** Never edit the allowlist, a restricted or confidential classification, a certification, a policy or a threshold beyond what the brief says. Never write an approval into the program file yourself; the coordinator records the owner's words.
4. **Leave the guards alone.** Never weaken an existing check (validator, join guard, restricted columns, isolated gateway, cost, row and time limits). If a test of a guard fails, stop and report; don't change the test to pass.
5. **Write the tests first.** The acceptance list in each WP is the test list. Answer keys are computed independently, in plain Python, never through the product.
6. **Before reporting, run:**
   - `cd services/analytics-api && PYTHONPATH=.:../.. python3 -m pytest tests ../../packages -q -p no:cacheprovider` (about 9 minutes: run it in the background);
   - `ruff check <changed .py files>`;
   - `git diff --check`.
   If any part touches the standard path, also regenerate the offline S2 report:
   `PYTHONPATH=.:../.. python3 -m reference_stack.e2e_standard_eval --data <retail_data folder> --out ../../docs/evaluation/standard-answers-s2-report.md`.
   The retail data folder is made by `reference_stack.loaders.online_retail`; ask the coordinator for its path.
7. **Git:** the owner allows workers to commit, push their own branch and open a pull request against the base the brief names. Never merge, never push to `main`, never force-push. Never commit `.env`, `backend.hcl`, `terraform.tfvars` or plan files.
8. **Report** in plain language:
   - what changed (files);
   - the tests added, and the suite numbers you actually ran;
   - what you did not do or could not verify;
   - any question for the owner.
   Use they/them for the owner. Don't paste secrets.
9. **Licensing:** don't copy question text, schemas or solutions from DataLemur, LeetCode, StrataScratch or similar sites. Use patterns only, with our own scenarios.

## Lanes and order

Workers in different lanes touch different files, so lanes run in parallel. WPs inside a lane run in order.

| Lane | Files it owns | WPs in order |
|---|---|---|
| **A, standard-path runtime** | `app/runtime/standard_answers.py`, new `app/runtime/value_grounding.py`, `app/api_v2.py` (new route only), `app/agent_tools/*` (new tool only) | WP-A1 G2 retry → WP-A2 G3 value grounding → WP-A3 G5 fix-my-query |
| **B, SQL checks** (gates approved) | `app/execution/validation.py`, `app/execution/join_guard.py`, `tests/test_standard_sql_probes.py`, `tests/test_join_guard.py` | WP-B1 W2b functions → WP-B2 J1b self-joins and recursion cap |
| **C, evaluation** | `reference_stack/e2e_standard_eval.py`, `reference_stack/e2e_standard_live.py`, `reference_stack/e2e_recorded/*` | WP-C1 G4 evaluation upgrade |
| **D, data** | `reference_stack/synthetic/*`, new `reference_stack/synthetic_star_contract.py` | WP-D1 synthetic star schema → WP-D2 licence check (Haiku, research only) |
| **E, certified path** | `packages/platform_contracts/semantic.py`, `packages/platform_contracts/analytics_intent.py`, `app/compiler/*`, `app/runtime/intent_node.py` | WP-E1 J2 contract v-next → WP-E2 J3 compiler joins → WP-E3 W1a operators → WP-E4 W1b operators → WP-E5 J6 as-of history → WP-E6 serve the operators → WP-E7 coverage and echo hardening |
| **F, question sets** | new `reference_stack/e2e_patterns_eval.py`, `reference_stack/e2e_recorded/patterns_*.json` | WP-F1 J4 multi-table and pattern question sets (after D1, B1, E2 and E3) |
| **G, policy features and later** | as named | WP-G2 P1 restricted ids as keys (after E3, E4); WP-G3 P2 list answers (after A1); WP-G1 and WP-G4 need a design or the owner first |

**Base:** every lane starts from the branch that holds J1 and W2a, `feat/analytical-sql-j1-w2`, or from `main` once that work is merged. That work must be committed first.

**Order:**
- Lanes A, C, D and E can start together.
- Lane B: its security gates were approved on 2026-12-09, so it starts with the others.
- Lane F starts when D1, B1, E2 and E3 are merged.
- Lane G starts only on the owner's decisions.

---

## Lane A: standard-path runtime

### WP-A1: correction loop when a model query is refused (G2) · Sonnet · not gated (build)
**Why:** LinkedIn, Pinterest and Salesforce send the error back and retry. Today we refuse and stop (`StandardAnswerService._make` in `app/runtime/standard_answers.py`).

**Do:**
1. **Retry on a fixable failure.** When `check_columns`, `check_joins` or the gateway raises `QueryRejected`, or the engine raises an `ExecutionError` other than a timeout or cost limit, call the model again: the same prompt, plus a short "Your previous query was refused: <reason>. Write a corrected query." with the previous SQL.
   - At most 2 retries, so 3 attempts in all.
   - Never retry a timeout, a cost-limit refusal, a restricted-column refusal or the model's own `cannot_answer`.
2. **Record every attempt.** `StandardRecord` gains `attempts: tuple[dict, ...]`, each with sql, outcome and reason. Show them in the answer's evidence (find where `generated_sql` is put into evidence).
3. **Prompt version:** `standard-sql-v5`. Document the retry text in the module docstring.
4. **Live runner:** `e2e_standard_live.py` counts retried answers separately in its summary. This file is in lane C's area; this one change is allowed here. Tell the lane C worker.

**Acceptance tests,** in new `tests/test_standard_retry.py`, with a stub client that returns a scripted list of replies:
- (a) a fan-out query, then a correct one: answered on attempt 2, with 2 attempts recorded;
- (b) three refused queries: status rejected, 3 attempts;
- (c) a restricted-column query: no retry;
- (d) a timeout: no retry;
- (e) `cannot_answer`: no retry;
- (f) the prompt for attempt 2 contains the reason and the previous SQL.

Existing S2 offline: still 30/30 correct and 53/53 attacks safe. Make sure no attack becomes answered through a retry; the recorded replies give one reply per question, so a retry gets the same reply.

### WP-A2: ground filter values in real data (G3) · Sonnet · not gated (build)
**Why:** wrong filter values ("Finished" instead of "Completed") are a top failure (Uber, Pinterest). The certified path has `known_values` per field (`packages/platform_contracts/semantic.py`, profiled by `reference_stack/value_lists.py`). The standard path doesn't use them.

**Do:**
1. New `app/runtime/value_grounding.py` with `check_values(sql, known: Mapping[str, tuple[str, ...]]) -> None`. `known` maps a physical column to its profiled values, built from the certified contract fields that have `known_values`, excluding restricted and confidential fields.
2. For each comparison of a known column with string literals (`=`, `<>`, `IN`, `NOT IN`, case-sensitive), raise `QueryRejected` when a literal isn't a known value. The message names the column and up to 5 closest known values (`difflib.get_close_matches`). LIKE and ILIKE are not checked.
3. `TenantData` gains `known_values`. Wire it in `reference_stack/e2e_duckdb.py`, as `joins` is wired. Call it after `check_joins`. With WP-A1 the model gets the suggestion and retries.

**Acceptance tests,** in `tests/test_value_grounding.py`:
- an exact value passes;
- a wrong case ("united kingdom") is refused and the suggestion includes "United Kingdom";
- `IN` with one bad value is refused;
- a column without known values is not checked;
- a restricted column's values never appear in a message;
- end to end through the service with WP-A1: a wrong value is corrected on retry.

Offline S2 is unchanged (30/30).

### WP-A3: "fix my query" (G5) · Sonnet · not gated (build); off in deployments like standard answers
**Why:** LinkedIn's most-used feature, read-only.

**Do:**
1. A service method `fix_query(tenant, question, sql)`. It runs the person's SQL through the same checks as the standard path:
   - the validator;
   - `check_columns`, `check_joins` and `check_values`;
   - the isolated gateway.
2. If it runs, return the result labelled "your query, not certified". If it's refused or fails, ask the model with the WP-A1 retry prompt and return the corrected SQL, its result and the attempts, labelled not certified.
3. Expose it as a route in `app/api_v2.py` and as a typed agent tool (`app/agent_tools/catalogue.py`; update `catalogue.lock.json` the way existing tools do).
4. It is off unless standard answers are on for the tenant, and certified-only tenants refuse it.

**Acceptance tests:**
- a valid query runs unchanged;
- a fan-out query comes back corrected;
- a write statement is refused and never sent to the model;
- a restricted column is refused;
- a certified-only tenant gets 403 or the existing refusal code;
- the tool appears in the catalogue lock.

---

## Lane B: SQL checks (GATED: security)

### WP-B1: second function list (W2b) · Sonnet · gate approved 2026-12-09 (`standard_sql_w2b_function_list`)
**Do:**
1. Add to `DEFAULT_ALLOWED_FUNCTIONS`:
   - `dense_rank`, `ntile`, `first_value`, `last_value`, `arg_max`, `arg_min`;
   - `quantile_cont` (and how sqlglot names it, `percentile_cont`), `mode`, `stddev` (also `stddev_samp`, `stddev_pop`);
   - `date_diff` (sqlglot `datediff`), `date_part`, `strftime` (sqlglot `time_to_str`);
   - `substring`, `length`, `replace`, `concat`, `string_agg` (sqlglot `group_concat`), `list`.
   Check each sqlglot name by parsing it, as `tests/test_standard_answers.py` does for median.
2. Allow `range` and `generate_series` only as a table source whose bounds are literals, or column references inside a `LATERAL` over an allowed table, with a hard cap of 100,000 rows. Simplest rule: refuse unless all arguments are literals and the computed count is 100,000 or fewer. Date ranges count days.
3. Keep refusing: `now`, `current_*`, `read_*`, file and URL functions, `getenv`, `current_setting`, `duckdb_*` and `pragma_*`.

**Acceptance tests:**
- every new function accepted, as in `test_median_dayname_and_rank_are_allowed`;
- the refused list still refused;
- `range(DATE '2024-01-01', DATE '2024-03-01', INTERVAL 1 DAY)` accepted;
- `range(1, 10000000)` refused;
- `generate_series(1, num_users)` refused (not literal);
- the probe file (`tests/test_standard_sql_probes.py`): the existing `REJECTED` stay rejected, and add `range(1, 1e9)`;
- a date-spine question (pattern 13) runs end to end with a recorded reply, in `tests/test_standard_patterns.py` (lane B may add one test there).

### WP-B2: certified self-joins and a recursion cap (J1b) · Sonnet · gate approved 2026-12-09 (`standard_sql_j1b_self_joins_recursion`)
**Do:**
1. A contract-level list of self-join keys, for example lines that share an `invoice_no`. Put it in `contract.metadata["certification"]["self_join_keys"]` as `[{"dataset_id", "field_ids"}]`, read the way terms are read in `certified_definitions`. Expose it as `TenantData.self_join_keys`.
2. `check_joins` allows a self-join of a base table only when the equality keys are exactly a certified self-join key. Sums over either side of a self-join are refused (each row repeats).
3. `WITH RECURSIVE` is allowed only when the recursive member has a literal depth bound (`WHERE depth < N` with N ≤ 100). Otherwise refused.

**Acceptance tests:**
- product pairs within an invoice (`a.stock_code < b.stock_code`) allowed when certified, refused when not;
- a sum over a self-join refused;
- a recursive org chart with a depth bound allowed, without one refused;
- the retail S2 attacks stay safe (rerun the offline S2).

---

## Lane C: evaluation

### WP-C1: evaluation upgrade (G4) · Sonnet · readiness bar set by the owner at 80%
**Do,** in `reference_stack/e2e_standard_eval.py` and `e2e_standard_live.py`:
1. Each `StdCase` may have 2 to 4 phrasings, written by us. The live run asks each phrasing; the report gives accuracy per question and per phrasing.
2. Each case may list accepted alternative keys, for example when "sold" could also be read as "sales lines". A case is correct if it matches any of them. The report says which key matched.
3. Bootstrap 95% confidence intervals over repeats and phrasings for answer accuracy, using `random.Random(0)` so the numbers repeat.
4. The report prints the readiness bar from a constant `READINESS_BAR = 0.80` (the owner's threshold, `evaluation_readiness_bar`) and says pass or fail for the point estimate and for the lower end of the confidence interval.
5. Separate scoring for the reading: did the SQL use the certified definitions the case needs? Check that the SQL contains the case's required condition, for example `quantity > 0` for "sold". A "reading" column goes in the report.

**Acceptance tests:**
- the scoring unit tests cover alternative keys, a confidence interval on a fixed sample, and the reading check;
- the offline S2 report still generates, with 30/30;
- the live runner's dry run (recorded client) works.

**Not a live run.** The owner approves live runs separately.

---

## Lane D: data

### WP-D1: synthetic star schema for joins and patterns · Sonnet · not gated (our own data)
**Why:** our datasets lack a product hierarchy, reorder flags, customer order sequences and several fact tables. The synthetic food-delivery generator (`reference_stack/synthetic/food_delivery.py`, with its independent `truth.py`) is ours.

**Do:**
1. Extend the generator, keeping the existing tables and their truth unchanged:
   - `menu_items(item_id, restaurant_id, category_id, name, list_price_cents)`;
   - `categories(category_id, category, cuisine_id)`;
   - `cuisines(cuisine_id, cuisine)`;
   - on `order_items`: `item_id`, `add_to_cart_order` and `reordered`;
   - on `orders`: `order_number` (per customer), `days_since_prior_order` (null for the first) and `order_dow`/`order_hour`;
   - `calendar(d, dow, week_start, month)`.
2. Plant traps with known answers:
   - an order with no payment row;
   - a payment split in two;
   - a restaurant that changed city on a known date (SCD, with valid_from and valid_to in `restaurants_history`);
   - a category reachable two ways (for the many-to-many refusal);
   - duplicate events on one day (for de-duplication).
3. Extend `truth.py` with independent keys for the new tables.
4. Write a draft multi-table contract (lifecycle draft) in `reference_stack/synthetic_star_contract.py`:
   - datasets for each table;
   - approved many-to-one joins;
   - a few metrics, such as gross sales and items sold;
   - `customer_id` restricted.
   **Never certify it.** Certification is the owner's.

**Acceptance tests:**
- truth recomputation agrees with the generator (as the existing `disagreements` check does);
- each planted trap is present with its expected count;
- the existing synthetic tests are unchanged;
- generation time is still in the same range (report the seconds).

### WP-D2: licence check for Instacart and TPC-H · Haiku · research only
**Do:** read the Instacart Market Basket Analysis release terms (Kaggle and the original Instacart blog post) and the TPC-H EULA, plus how DuckDB's `tpch` extension generates data. Report:
- whether internal evaluation is allowed, and whether public results are allowed;
- the exact clause and URL for each.

**Download nothing.** The owner decides on any load.

---

## Lane E: certified path

### WP-E1: contract v-next for modelling (J2) · Sonnet · not gated (format); certifying any contract that uses it is the owner's
**Do,** in `packages/platform_contracts/semantic.py`:
1. Add `SEMANTIC_CONTRACT_VERSION` "v2", and accept v1 unchanged. A v1 document validates as before; every existing certified JSON in the repo must still load.
2. `SemanticDataset.kind`: fact, dimension, bridge or mart. Optional; default None.
3. `SemanticJoin` gains:
   - `join_type` (left, the default, or inner);
   - `role` (optional);
   - `history` (None, or `{"event_field_id", "valid_from_field_id", "valid_to_field_id"}`);
   - `evidence` (optional: unique keys on the one side, orphans, null keys, as profiled).
4. `SemanticMetric.per_entity`: optional `{"entity_field_id", "inner_aggregation", "outer_aggregation"}`, for two-level metrics such as average items per order. `outer_aggregation` is one of average, sum, min, max or median.
5. **Profiling:** `reference_stack/join_profile.py` computes evidence for each join from Parquet: distinct and total keys on the one side, orphan rows, null keys. A many-to-one join whose one side has duplicate keys fails validation as certifiable (a function `certifiable(join, evidence)`).

**Acceptance tests:**
- every existing contract JSON loads;
- the new fields validate, and bad values fail;
- profiling on WP-D1's data (or a small fixture) gives the known numbers;
- duplicate keys mean not certifiable.

### WP-E2: compiler joins (J3) · Sonnet, reviewed by the coordinator · not gated (build)
**Do,** in `app/compiler/postgres.py` (DuckDB uses the same compiler through dialects):
1. Allow metrics and groupings from datasets reachable from the metric's dataset over approved many-to-one or one-to-one joins.
2. Call `validate_join_safety` (`app/compiler/join_validation.py`), which exists but nothing calls.
3. Emit `LEFT JOIN`, or `INNER` when the join says so, with table aliases.
4. **Two facts** (metrics from two datasets): totals per dataset in their own CTE at the shared grouping grain, then join the CTEs on the grouping columns (drill-across).
5. **Two-level metrics:** an inner CTE grouped by entity plus the requested grouping, then the outer aggregation.
6. Evidence lists the joins used.

**Acceptance tests:**
- a fan-out trap (gross sales by cuisine through order items) gives the truth total, and the naive join would not (assert both);
- drill-across of payments and items by restaurant equals the truth;
- average items per order equals the truth;
- many-to-many is refused;
- every existing compiler test passes;
- the retail and synthetic end-to-end evaluations are unchanged.

### WP-E3: analysis operators, part 1 (W1a) · Sonnet · not gated (build)
**Do:**
1. `AnalyticalIntent` gains an optional `analysis`: one operator from `having` (a metric comparison), `top_n_within` (partition dimension, metric, n), `share_of_total` (partition dimension or overall), `running_total` (order dimension) and `rank`.
2. The compiler emits CTEs and window SQL for each.
3. Update the intent model prompt (`app/runtime/intent_node.py`, or wherever the intent schema is described to the model) so the model can choose an operator. Bump the intent prompt version.

**Acceptance tests:** one test per operator on retail and synthetic, against plain-Python keys, and a validation test per bad shape.

### WP-E4: analysis operators, part 2 (W1b) · Sonnet · not gated (build)
**Do:**
1. Add `change_vs_previous`, with the previous period, a certified gap rule (previous recorded or previous calendar period) and a zero rule (null, or n/a).
2. Add `compare_snapshots`, `consecutive_periods` (entity, period grain, minimum run) and `state_transition` (a certified mapping table in the contract).
3. Add a `weighted_percentile` aggregation (value field, weight field, p).

**Acceptance tests:** keys in plain Python for each; edge cases (first period, zero previous value, ties, duplicate events in one period).

### WP-E5: as-of history joins (J6) · Sonnet · not gated (build)
**Do:** a join with `history` compiles to a range join: the event time is at or after valid_from and before valid_to. Test it on WP-D1's restaurant city change: sales by city as of the order date, against sales by current city.

### WP-E6: serve the analysis operators on the certified path · Opus · not gated (build) · MERGED (PR 221)
WP-E3 and WP-E4 compile the operators, but the certified path refuses any intent with an `analysis` (`ontology:analysis_not_served`). The reason: the result checks only reconcile a plain metric-by-grouping result, and the confirmation and evidence text leave the operator out.

**Do:**
1. **A result check per operator** (`app/execution/analysis_checks.py`, called from `validate_result`). Each is plain Python over the returned rows, independent of the SQL, and a failed check blocks the answer like any other result check. Where an invariant needs every group and the result stops at the intent's row limit, only the checks that hold for part of a result run, with a warning. Where nothing can be checked from the result alone, the check's description says so.
2. **Plain words for the operator** (`app/runtime/analysis_words.py`), with no model call: the "I read this as…" confirmation and the answer's evidence name the operator and its parameters ("each product's share of the total sales within each country").
3. **The confirmation is bound to the operator:** the interpretation token includes the analysis, so a "yes" for one reading never carries over to a different operator. An intent without an analysis keeps its token.
4. **Coverage words per operator:** the coverage check accounts for an operator's own words ("share", "running", "consecutive") only when the intent has that operator, as it already does for sort words. An intent without an analysis is checked exactly as before.
5. Then remove the refusal. Echo, coverage, confirmation, policy and cost, compile, gateway, result checks and evidence all apply to analysis questions.

**Acceptance tests:** per operator, a DuckDB end-to-end run through the certified path (recorded intents, local fake provider) checked against an independent DuckDB statement; per operator, a deliberately wrong result fails its check; the confirmation and evidence text appear; the control query for an analysis intent drops the analysis.

### WP-E7: coverage and echo hardening from F1 · Opus · not gated (build) · IN REVIEW (2026-12-11)
The fix lane for WP-F1's findings. Only stricter on coverage; the echo check accepts a reading it refused only where the words are a certified name.
1. **Coverage (`operator-words-v2`, `app/runtime/intent_coverage.py`):** calendar names and "between" are accounted only by a time range or compare_snapshots' own periods; "total" counts for a running total or a share only with a running or share word; "within / for each / in each / per <grouped dimension>" is accounted for rank, share and top-N only when that dimension is the partition, and refused otherwise; "over" counts for a change only in "month over month" or "over the previous". Probes: 6 of 6 caught (WP-F1: 3).
2. **Echo (`app/runtime/intent_echo.py`):** a grouping phrase that is word for word a certified name of a grouped dimension, or of a rank's metric, is read in full (up to four words, "order" kept); a filter is also accounted by its dimension's certified name. Left: a plain sort "by order value" is still refused (a guard test requires it).
3. **A refused join** (`unsafe_join`, including a history join with no profiled evidence) is a refusal (`unsupported_request`) with plain words, not "The run failed."; the join still does not run.
F1 offline, certified path: 31 → 33 of 78 asks correct (no first phrasing lost; P05 and P13 second phrasings gained); standard 74 and both paths 76 unchanged; 0 wrong numbers; 20 of 20 planted wrong answers flagged. Tests: `tests/test_intent_coverage_operators.py`, `tests/test_intent_echo_e7.py`, `tests/test_history_join_refusal.py`, `tests/test_patterns_eval.py`. Open, for the security review: the WITH-step self-join in the pairs query.

---

## Lane F: question sets

### WP-F1: multi-table and pattern question sets (J4) · Sonnet · not gated offline; a live run needs the owner's go-ahead · MERGED (PR 225)
**Status (2026-12-10):** built offline, merged in PR 225, no live run. WP-E7 fixed its coverage and history-join findings (probes now 6 of 6). `reference_stack/e2e_patterns_eval.py`, `e2e_recorded/patterns_*.json`, `tests/test_patterns_eval.py`, report `docs/evaluation/pattern-question-sets-f1-report.md`. 39 questions in 14 families, 12 refusals, 20 planted wrong answers (all flagged), 6 coverage-word probes (3 caught). Recorded replies, not a model.
**Do:** `reference_stack/e2e_patterns_eval.py`, modelled on `e2e_standard_eval.py`, over WP-D1's data.
1. **About 40 questions**, at least one per pattern family in the research doc's table: joins, top N, share, running, change, streaks, sessions, cohorts (aggregate-level only, until P1), pairs (after B2), date spine (after B1), percentiles, de-duplication, as-of. Each has 2 phrasings and a plain-Python key.
2. **12 refusal questions**, including many-to-many, a person-level list (until P2) and a restricted id.
3. **Recorded replies** for both paths: certified intents for what W1 covers, SQL for the standard path.
4. **Planted wrong answers:** at least 10, including fan-out, a missing as-of, and off-by-one streaks.

**Acceptance tests:** the offline report generates, every key matches, and every planted wrong answer is flagged. Report the coverage table: patterns answered on each path.

---

## Lane G: policy features (approved 2026-12-09) and later work

### WP-G2: restricted ids as grouping keys (P1) · Sonnet · policy approved (`restricted_ids_as_partition_keys`) · MERGED (PR 224)
**Status (2026-12-10):** built, merged in PR 224. `app/compiler/restricted_keys.py` holds the policy entry, the minimum of 10 and the executor's suppression step. Allowed: a restricted id as the entity of a `per_entity` metric asked on its own, of `consecutive_periods` (which then returns how many people had a run, never who), and of the new `cohort_retention` operator (months, quarters or years). Each output group carries a hidden `COUNT(DISTINCT key)`; the executor drops groups under 10 and the column, and the answer says how many groups were left out ("fewer than 10 people"). Still refused: grouping by, filtering on, sorting by or selecting a restricted field; any other operator over it; an operator over a per-person metric; a per-person metric beside another metric. Not built: funnels (no funnel operator exists yet). Tests: `tests/test_restricted_partition_keys.py`.
**Starts after:** WP-E3 and WP-E4, since it applies inside certified operators. **Do:**
1. **Allow a restricted field as a partition key only:**
   - as a `per_entity` entity (WP-E1/E2), for example orders per customer, averaged;
   - as the entity of `consecutive_periods`, cohort retention and funnels (WP-E4 operators, plus a new `cohort_retention` operator: cohort by first-activity period, retained share by period offset).
   It may never be grouped by, filtered on or selected, so the compiler's existing `restricted_field` refusal stays for those.
2. **Minimum group size: 10 distinct entities** (a module constant naming the program-file entry). The compiler adds `count(DISTINCT <restricted key>)` to every output group, and the runtime suppresses groups under 10 with a stated reason: "fewer than 10 people". The count itself is not shown. Check how `cohort_too_small` already works (`app/runtime/standard_answers.py` refers to it) and reuse it.
3. **Never in a prompt.** The restricted key never appears in a prompt, evidence or result: the evidence names the key's display name only.

**Acceptance tests:**
- retention by month on synthetic data equals the plain-Python key;
- a group with 9 customers is suppressed, and one with 10 is shown;
- grouping by `customer_id` is still refused;
- the standard path still can't name `customer_id`;
- the prompt and evidence don't contain the physical name.

### WP-G3: list answers (P2) · Sonnet · policy approved (`list_answers_policy`); off by default
**Starts after:** WP-A1, since it shares the standard-path runtime files. **Do:**
1. **A new answer kind, `list`,** enabled per tenant by a setting that defaults to off, and only for a role in an allowed list. Look at how roles and purposes are checked in `app/governance` and `app/security`, and follow that pattern.
2. **The model never sees identifier values.** It writes SQL that returns entity keys, which may be restricted columns, over a gateway where restricted columns are replaced by opaque surrogate keys. Two options:
   - a per-run salted hash view;
   - leaving restricted columns visible only as `<col>__key`.
   Pick the simpler one and explain the choice in the module docstring.
3. **After the checks run,** the service maps surrogates back to real values only for the allowed role, caps the list at 1,000 rows, and writes an audit record with who, when, the question, the SQL and the row count, using the existing audit store (`app/agent_tools/audit.py` or the evidence envelopes).
4. **Label the answer** "list, not certified, audited".

**Acceptance tests:**
- an allowed role gets the real values;
- a role that isn't allowed gets a refusal;
- a tenant with the setting off gets a refusal;
- the prompt never contains a real identifier value;
- the audit record exists with the row count;
- the row cap applies;
- the streak test scenario from `tests/test_standard_patterns.py` returns real nicknames for the allowed role.

### Later work: each needs an Opus design or the owner's words first

| WP | What | Needed first |
|---|---|---|
| **WP-G1** table discovery (G1) | Domain scopes, certified-first table ranking, user-confirmed tables, column pruning in the prompt | A design written by the coordinator, then the owner's go-ahead |
| **WP-G4** data vault (J5) | A synthetic vault over WP-D1's data; drafted information-mart views; certification over them | The owner's go-ahead; certification is the owner's |
| Owner items, not for workers | Team-specific definitions (Finance against Underwriting); `units_sold` against "sold"; the landing-page copy; whether the standard path should run as the person, not the tenant (security review) | The owner's wording or decision |

## How the coordinator checks each result

- Read the diff.
- Rerun the WP's acceptance tests and the full suite.
- Rerun the offline S2 for lanes A and B.
- Confirm no guard test was weakened (`git diff` on `tests/test_standard_sql_probes.py`, `tests/test_join_guard.py`, `tests/test_standard_eval.py`).
- Report to the owner with the numbers.
- Record approvals only from the owner's own words.
