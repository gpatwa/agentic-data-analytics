# Analytical coverage: joins, window functions, partitions and aggregates

Status: **Proposed; J1 and the first part of W2 built on 2026-12-09** on the owner's "Yes, build them" (program file `analytical_sql_j1_w2_first`): the standard path's join guard, the `EXISTS` fix and `row_number`, `lag` and `lead`. The four DataLemur problems are test questions (`tests/test_standard_patterns.py`) and pass with recorded SQL; no live-model run yet. Everything else is not approved. Written 2026-12-09 on the owner's direction: joins across tables, window functions, partitioning and aggregates are core to analytics in every domain, and the product must support the modelling patterns customers use, from star schemas to marts and data vault. Reference: DataLemur's Instacart SQL case study (read 2026-12-09; paraphrased, not copied). Everything is proven on DuckDB first and carried to Databricks and Snowflake afterwards. Each stage below needs the owner's go-ahead.

## Where we are today (checked in the code on 2026-12-09)

| Piece | What it does today |
|---|---|
| Contract format (`packages/platform_contracts/semantic.py`) | Can already describe a join: the two datasets, key fields, cardinality (one-to-one, many-to-one, one-to-many, many-to-many) and an `approved` flag. Every certified contract so far has `joins: []`. |
| Join safety check (`app/compiler/join_validation.py`) | Exists and fails closed: it allows only approved many-to-one (or one-to-one) paths from the question's main table, and refuses many-to-many joins and metrics from more than one table. **Nothing calls it.** |
| Certified answers (`app/compiler/postgres.py`) | **One table per query.** Its docstring says joins are "a later milestone"; a metric or grouping from another table is refused. |
| Model-written SQL (standard path, `app/execution/validation.py`) | **Joins are allowed with no checks.** `JOIN ... ON`, `CROSS JOIN` and `FROM a, b` all pass the validator. Nothing checks the join keys or that a row isn't counted twice. |
| How multi-table data was handled | Flattened in advance. Olist got an `olist_orders` table with `payment_total` summed per order first (`reference_stack/olist_prepare.py`), and the synthetic tenant uses prepared views. That's sound, but someone has to build a view for every question shape. |

So the certified path can't answer "sales by restaurant cuisine" unless someone builds a view first. The standard path can answer it, but it can also silently count rows twice. **That second point is a correctness risk today, not just a missing feature.**

## The problem joins create: counting twice

Most wrong answers in multi-table analytics come from a few well-known traps. The design is built around refusing or handling each one.

| Trap | Example (food delivery) | Safe handling |
|---|---|---|
| **Fan-out** (join to a table with more rows per key) | Sum `orders.total` after joining `order_items`: an order with 3 items counts 3 times. | Join only along many-to-one paths from the metric's table; otherwise aggregate first. |
| **Two facts on one dimension** (chasm trap) | Revenue from `payments` and item counts from `order_items` in one answer. | Aggregate each fact to the shared grain on its own, then join the results ("drill-across"). |
| **Many-to-many** | A restaurant in several cuisines. | Refused, unless a certified bridge table states how to share or count. |
| **Lost rows** | An inner join to `couriers` drops orders with no courier yet. | Left join from the fact by default; the contract says when inner is meant. |
| **Two roles for one dimension** | Order date and delivery date both use the calendar. | Each role is a separate named join. |
| **History** (slowly changing dimensions) | A restaurant moved city: report by the city then or the city now? | The contract certifies one choice per join: current or as-of the event date. |

## The design

### 1. The contract describes the model, not just tables

Extend `SemanticJoin` (in a new contract version, so old contracts stay valid):
- `join_type`: left (default) or inner;
- `role`: for a dimension used twice (order date, delivery date);
- `history`: none, or as-of, giving the event timestamp and the dimension's valid-from and valid-to columns;
- `evidence`: the profiled facts behind the cardinality.

Each table also gets a `kind`: fact, dimension, bridge or mart. That lets the product, the drafting agent and the reviewer read the model as a star, snowflake or vault.

**Cardinality must be measured, not declared.** Before certification, a check runs on the data, as the country list was profiled for retail:
- key uniqueness on the "one" side;
- orphan rows on the "many" side;
- null keys.

The numbers are saved with the certification. A many-to-one join whose "one" side has duplicate keys can't be certified.

### 2. Certified answers compile joins (the deterministic path)

- **One fact table:** start from the metric's table and left join the dimensions along approved many-to-one paths, more than one hop if needed (snowflake schema). Then call `validate_join_safety`, which is finally wired in.
- **Metrics from two fact tables:** aggregate each fact to the shared dimension grain in its own subquery, then join the results on that grain (drill-across). No symmetric-aggregate tricks are needed.
- **Many-to-many:** refused with a plain reason, unless a certified bridge exists. In that case, only distinct counts, or a stated weighting, are allowed.
- **Evidence:** every answer lists the joins used and their measured cardinality, so a reviewer sees how the tables were combined.

### 3. Model-written SQL gets join guards (the standard path)

- The prompt carries the certified joins as join conditions, as it now carries certified filters and terms. For example: `orders.restaurant_id = restaurants.restaurant_id (many orders to one restaurant)`.
- The validator refuses `CROSS JOIN`, comma joins, and joins on columns that aren't a certified join key.
- **Fan-out check:** for each join in the query, the validator works out its direction from the certified cardinalities. A sum or average over the "many" side reached through a one-to-many join is refused with a reason, unless the query aggregates first.
- When the guards can't tell, the answer is labelled uncertain rather than refused. The existing S3 verify step still applies.

### 4. Marts and data vault

- **Marts** are ordinary tables to the product, and the preferred way to certify: a fact table and its dimensions, already modelled by the customer's team (often with dbt).
- **Data vault** (hubs, links, satellites) is built for loading and history, not for questions. The product does **not** answer directly over a raw vault. Instead, it drafts information-mart views over the vault (a fact, dimensions with history from the satellites, point-in-time joins) as text for a data engineer to review. That's the same approach as `olist_prepare.warehouse_sql`, which writes a view and never runs it on a warehouse. Once someone applies the views, they're certified like any mart.
- **The drafting agent** (auto-ontology) proposes joins from profiling: matching names and types, key uniqueness and value overlap. A person certifies them, as with metrics today.

### 5. Carrying it to Databricks and Snowflake

- The SQL is built through the existing dialect layer, so joins need no engine-specific logic beyond quoting and date functions.
- Imported Databricks metric views and Snowflake semantic views (the E6 importer) carry joins. They map onto the extended `SemanticJoin` as drafts, never as certified.
- Nothing here needs a live warehouse until the owner approves a warehouse step.

## Beyond joins: windows, partitions and aggregates

### What we support today (tested on 2026-12-09)

| Analytical pattern | Example (grocery basket data) | Certified path (typed intent) | Standard path (model-written SQL) |
|---|---|---|---|
| Totals by group, time buckets (day to year) | Orders by department by month | **Yes** | Yes |
| Ratio of two metrics | Reorder rate = reordered / items | **Yes** (certified ratio metric) | Yes |
| Filter after aggregating (HAVING) | Products with at least 10 reorders | No: filters apply before aggregating | Yes |
| Several steps (CTEs, subqueries) | Per-product counts, then a summary by department | No: one flat query | Yes |
| Aggregate of an aggregate | Average basket size (items per order, then averaged) | No: metrics are one level | Yes |
| Joins | Products to aisles to departments | No: one table | Yes, **unguarded** (fan-out risk) |
| Top N within each group | Top 3 products in each department | No | Partly: `rank()` and `QUALIFY` pass; `row_number` and `dense_rank` are refused |
| Share of total, running totals | Each aisle's share of its department; cumulative product share (Pareto) | No | Yes: `sum() OVER (PARTITION BY ...)` passes |
| Change against the previous row or period | Days between a customer's orders; month over month | Only the two-period recipe | **No**: `lag` and `lead` are refused |
| Percentiles, spread | 90th percentile basket size; standard deviation | No | Median only; `quantile`, `stddev` and `date_diff` are refused |
| Pairs bought together (self-join) | Products bought together | No | Allowed, with no guard on result size |
| Two periods or snapshots as separate tables | Prior vs current order contents (the case study's task) | No | Yes (join or union) |
| Per-customer sequences and cohorts | Retention by order number; reorders per customer | **No**: customer ids are restricted | **No**: restricted columns are hidden |

### What the Instacart case study shows

The case study's own worked example uses only joins, `GROUP BY`, `HAVING` and a CTE. It asks which products were rarely reordered in one period but often in the next, compares the two order-contents tables, then summarises by department and aisle. Its data model is a small snowflake schema: two order-contents fact tables (one row per product in an order, unique on order and product), products, aisles and departments. Even this simple example needs three things the certified path lacks: joins, a filter after aggregating, and a two-step query.

The full public Instacart dataset (the Kaggle "Market Basket Analysis" release) adds an orders table with each customer's order number, day of week, hour and days since the previous order, plus a prior/train split. That's the data for the classic analyses: reorder rates, basket size, time between orders, top products per department, product pairs and cohorts. Those need windows (`lag`, `row_number`), partitions, two-level aggregates and per-customer partitioning.

### Gaps in our data

| Gap | Today | What fills it |
|---|---|---|
| A product hierarchy (product, aisle, department) | Online Retail II has only a stock code and description | Instacart or Olist (product categories); the synthetic menu can add one |
| A basket model (order to products, with cart position and a reorder flag) | Retail has invoice lines, without a reorder concept or ordering | Instacart; or add order items and reorder flags to the synthetic tenant |
| Customer order sequences (order number, days since the previous order) | Retail: `customer_id` is restricted and 23% of rows have none | Instacart's orders table; the synthetic tenant's customers and orders |
| Several fact tables at different grains | Synthetic only (orders, items, payments) | The synthetic tenant, then Instacart |
| A public, licence-clear multi-table dataset | Online Retail II is single-table; Olist is internal only | **Instacart licence to check first**: the Kaggle release came with competition and non-commercial terms. If it isn't usable, extend the synthetic tenant. |

### Gaps in approach and architecture

1. **The certified intent is one flat shape:** metrics by dimensions, with filters, sort and limit. Analysis needs a few more shapes. The proposal adds typed **analysis operators** that the deterministic compiler turns into CTEs and window SQL, so the model still never writes certified SQL:
   - `having`: a filter after aggregating;
   - `top_n_within`: a partition dimension, a metric and N;
   - `share_of_total`: within a partition;
   - `running_total`: ordered by a time or ranked dimension;
   - `change_vs_previous`: previous period or previous row, by `lag`;
   - `compare_snapshots`: two time ranges or two certified datasets with the same shape.

   Each one is small, typed and testable, and covers a whole family of questions.
2. **Metrics need a grain.** "Average basket size" is items counted per order, then averaged. The contract adds `per_entity` to a metric (aggregate per order, then average, sum or take a percentile). The compiler builds it as two levels. This also covers "orders per customer" and "spend per session".
3. **Restricted keys as partitions.** Cohorts, retention and "days between a customer's orders" all partition by customer, but `customer_id` is restricted and hidden. Proposal: a restricted key may be used **only** to partition or count inside a certified operator, never shown, and every result needs a minimum group size (for example 10 customers). **This is a policy decision for the owner,** because it changes what restricted means.
4. **The standard path's function list is too narrow for real analysis.** Proposed additions: `row_number`, `dense_rank`, `lag`, `lead`, `ntile`, `percent_rank`, `cume_dist`, `first_value`, `last_value`, `quantile_cont`, `stddev`, `date_diff`, `strftime`, `count_if` and `string_agg`. All are read-only, but **the allowlist is a security setting**, so the owner approves it, as on 2026-12-08.
5. **Guards for heavy queries on the standard path.** Self-joins (product pairs) and windows over 30 million rows can run long or return huge results. Proposal: refuse a self-join unless both sides are reduced first, and use the existing cost check (an estimate) plus a row cap on the result.
6. **Evaluation has to cover each pattern.** One question set per family (joins, top N, share, change, percentiles, sequences, pairs, snapshots), with keys computed in plain Python and planted wrong answers. That's how retail S2 was proved.

## Worked examples the product must answer (DataLemur, all rated Hard)

The owner gave four public interview problems as the bar: the product should answer each one and show the SQL. The problems are paraphrased here. DataLemur's terms allow private viewing only, so the test questions (`tests/test_standard_patterns.py`) use the same four patterns with our own scenarios, tables and rows. The wider review of FAANG-style patterns and big-tech analytics systems is in `docs/design/ANALYTICS_EXPECTATIONS_RESEARCH.md`. For each, the agent wrote its own SQL on small test tables with the same columns, ran it in DuckDB, and passed it through the standard path's checker (2026-12-09). The SQL was checked by hand against the test rows only; the four problems aren't loaded into any evaluation yet.

| Problem | What it asks | Techniques | Standard-path checker today | Certified path today |
|---|---|---|---|---|
| **Marketing touch streak** | Contacts with marketing touches in 3 or more consecutive weeks who also asked for a trial; return their emails | Week buckets, de-duplicated contact weeks, gaps and islands (`row_number` per contact) or `lag`/`lead`, a subquery for the trial, join to contacts | **Refused**: `row_number`, `lag` and `lead` aren't allowed, and `EXISTS` is wrongly refused as a "function" | No |
| **Advertiser status** | Each advertiser's new status (new, existing, churned, resurrected) from yesterday's status and today's payments | `FULL OUTER JOIN`, `COALESCE`, a `CASE` state machine | **Allowed**; correct on the test rows | No |
| **Median from a frequency table** | The median searches per user, from a table of (searches, number of users) | Weighted median: expand rows with `generate_series` and take the median, or cumulative sums | Expanding: **refused** (`generate_series`). Cumulative-sum version: **allowed**, gives 2.5 as expected | No |
| **Year-on-year growth** | Spend per product per year, the previous year's spend and the percentage change | Year extraction, aggregate in a CTE, `lag` partitioned by product, `NULLIF` against division by zero | **Refused** (`lag`) | Only the two-period recipe, not a series |

So with today's checker, model-written SQL answers 2 of the 4 (one only through a workaround). Certified answers handle none.

### What the examples add to the gaps

1. **`EXISTS` is refused by mistake.** The checker treats it as a function. It's a read-only predicate like `IN`, so this is a checker bug to fix in J1.
2. **Window functions are the biggest blocker.** Three of the four need `row_number`, `lag` or `lead`. This confirms W2, with `row_number`, `lag` and `lead` first.
3. **Row generators** (`generate_series`, `range`, `unnest`) can create unbounded rows. Proposal: allow them only with a literal bound, or a bound taken from a column, under the result row cap. Otherwise keep refusing them, and teach the cumulative-sum method in the prompt. For certified answers, add a `weighted_percentile` aggregation (value column, weight column).
4. **New analysis operators** for the certified path (W1):
   - `consecutive_periods`: entity, period grain, minimum run length. Covers streaks and gaps and islands.
   - `change_vs_previous`: gets two certified choices. One is whether to compare with the previous recorded period or the previous calendar period (a product with no sales in a year). The other is what to show when the previous value is zero.
   - `state_transition`: a certified rule that maps (previous state, event) to a new state. Covers churn, resurrection and lifecycle status, and needs a full outer join in the compiler.
5. **Answers that list people.** The touch-streak answer is a list of emails, and the status answer is a list of advertisers. The product was built for aggregates, and identifiers and emails are restricted. Marketing audiences and churn lists are a core MarTech use. Proposal (P2): a separate "list" answer type, off by default. It returns identifiers only to a role allowed to see them, is audited, has a row limit, and is never shown to the model. **This is a policy decision for the owner.**
6. **The question sets need these shapes**, not just aggregates: streaks, state changes, weighted medians and series of changes, each with a key computed in plain Python.

## How to prove it on DuckDB

| Dataset | Why | Licence |
|---|---|---|
| **Synthetic food delivery** (`reference_stack/synthetic`) | Already has 7 related tables (orders, order_items, payments, restaurants, couriers, customers) and an independent truth module. Every trap above can be planted on purpose with a known answer. | Ours |
| **A data vault built over the synthetic data** | Proves the vault-to-mart route end to end: hubs, links and satellites generated from the same truth, then the drafted marts certified and checked. | Ours |
| **A public star schema** (for example TPC-H generated by DuckDB's `tpch` extension) | A familiar, larger multi-fact schema for credibility. | **To check first**: the TPC licence limits publishing results as benchmarks |
| **Olist** | Real multi-table e-commerce data with the payments fan-out trap. | Internal use only (non-commercial licence); not for public material |

A question set like S2, but about joins: about 30 multi-table questions covering each trap, plus refusal questions (many-to-many with no bridge, a join on a non-key). Each is run on both paths:
- offline first, with recorded replies and planted wrong answers;
- then live with Sonnet 5.5 on the subscription, with the owner's go-ahead.

**Pass bar (proposed):** zero double-counted numbers on the certified path; on the standard path, every fan-out caught by the guard or flagged as uncertain.

## Stages (each needs the owner's go-ahead)

| Stage | What | Proves |
|---|---|---|
| **J1** | Standard-path guards: refuse cross and comma joins and non-key joins, the fan-out check, certified joins in the prompt, the self-join and row-cap guard | Closes today's double-counting and runaway-query risks |
| **J2** | Contract v-next: join type, role, history, evidence, table kind, metric grain (`per_entity`); profiling of key uniqueness and orphans | Joins and two-level metrics can be certified on measured facts |
| **J3** | Certified compiler: star and snowflake joins, `validate_join_safety` wired in, drill-across for two facts, two-level aggregates | Certified answers across tables |
| **W1** | Analysis operators in the certified intent: having, top N within, share of total, running total, change vs previous, compare snapshots, consecutive periods, state transition; weighted percentile | Certified window and partition answers |
| **W2** | Standard-path function list (windows first: `row_number`, `lag`, `lead`; then percentiles and dates), the `EXISTS` fix, bounded row generators; with the owner's security approval | Model-written analytical SQL; the four DataLemur examples |
| **D1** | Data: extend the synthetic tenant with a product hierarchy, reorder flags and order sequences; check the Instacart licence and load it into DuckDB if usable | Realistic multi-table data |
| **J4** | Question sets per pattern family, offline then live (Sonnet 5.5) | Accuracy numbers |
| **P1** | Restricted keys as partitions with a minimum group size (needs the owner's policy decision) | Cohorts and retention |
| **P2** | A "list" answer type for people and accounts: role-gated, audited, row-limited, never shown to the model (needs the owner's policy decision) | Audiences, churn lists |
| **J5** | Data vault: synthetic vault, drafted information marts, certification over them | The vault-to-mart route |
| **J6** | Slowly changing dimensions: as-of joins | History-correct answers |

Recommended order: J1, then D1 (data first, so every later stage is tested on realistic tables), then J2, J3, W1 and W2, then J4. P1, J5 and J6 follow.

## Decisions for the owner

1. Order: J1 then D1 (recommended), or go straight to the certified compiler (J2, J3, W1)?
2. Default join type: left from the fact (keeps all facts, recommended) or inner?
3. Many-to-many: refuse until a bridge is certified (recommended), or allow distinct counts only?
4. Data vault: draft marts for review and never query the vault directly (recommended), or also query it directly?
5. Public data: check the Instacart and TPC-H licences, or rely on the synthetic tenant only?
6. Restricted keys: may a restricted id be used only to partition, with a minimum group size, to allow cohorts and retention (P1)?
7. Standard-path functions: approve the W2 list (a security setting)?
8. Lists of people or accounts (P2): allow a role-gated list answer, or keep the product to aggregates only?
