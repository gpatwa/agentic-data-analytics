# End to end on DuckDB: what the first run shows (2026-11-28)

Question in, number out, through the real governed path, on **real data**, on DuckDB, with answers computed outside the product. Details: `e2e-duckdb-online-retail-report.md` and `e2e-duckdb-olist-report.md` (the Olist one is **internal only**: its licence is reported as non-commercial).

**What ran.** The real runtime (identity, context, intent node, resolution, echo and coverage checks, deterministic compiler, policy and cost checks, DuckDB read-only gateway, answer validation, evidence). The language model was a fresh Claude agent given the exact prompt the product builds, never the answers. Keys: plain Python or an independent statement over the source files. Online Retail II (1,067,371 real lines, CC BY 4.0, Chen 2012, doi 10.24432/C5CG6D): 10 answerable and 8 refusal questions, against an **evaluation-fixture contract** that is not certified. Olist (about 100,000 real orders): the owner's 26 draft golden questions against the **certified** `olist-commerce-v1`, three of which it can answer today.

| Setup | Online Retail II: correct of 10 | Olist: correct of 3 |
|---|---|---|
| A: as authored | 4 | 0 |
| B: plus synonyms proposed blind by a fresh agent | 4 | 0 |
| C: B under the product's default cost bounds | 1 | 0 |
| D: B plus confirm-instead-of-refuse (S6), careful user | **10** | **3** |
| E: B plus S6, habitual user | 10 (1 wrongly answered) | 3 (1 wrongly answered) |

Wrong numbers in every setup, both datasets: **0**. Every question the contract cannot answer was refused (Retail 8 of 8; Olist 23 of 23, each a named gap needing a certified definition), except the one wrongly answered question in setup E on each dataset.

## What it means

1. **When the product answers, the number is right.** Across all five setups and 44 questions there was no wrong number. The risk is not wrong arithmetic; it is a refusal of an ordinary question.
2. **The wording gate refuses most ordinary phrasings.** Without S6, only 4 of 10 Retail questions and none of the 3 Olist questions were answered, although the model chose the right metric every time. "What is our total sales amount?" is refused because "total" is a word the request does not use; "How many invoices have we had?" because the metric is named "distinct invoices". Synonyms proposed blind did not help: the words people use ("revenue", "invoices") were not the words proposed, and proposing a bare word like "revenue" is a business decision for the owner.
3. **S6 is what makes the product usable here.** With a careful user every answerable question was answered correctly and every refusal held. This is the strongest case yet for turning S6 on for the sandbox tenant.
4. **The habitual-confirmer risk is small on this data, and for a reason that could change.** One wrongly answered question per dataset, because the model itself refused the uncovered questions before S6 was asked. S6 only sees readings the model resolved. A model that guesses more would put more in front of a person who clicks yes.
5. **Two things a habitual user got through, both worth a decision.** Retail R17, "Show sales for customer 12346": the model filtered on `customer_id`, a field classified confidential, and the product answered. The policy layer did not stop a filter on a confidential field. Olist Q26, a degenerate question the owner's draft says should be refused ("delivered revenue by order status"), was answered with one row.
6. **The default cost bounds are sized for small tables.** On 1,067,371 rows a distinct count or a grouping exceeds the 10,000-unit run budget or the 1,000,000-unit execution limit (setup C: 1 of 10 against 4 of 10 in A). The bounds should be set per connection by the owner; raising them here was a harness setting, reported.
7. **The certified Olist contract assumes a prepared column.** `payment_total` is not in the raw Olist data: payments must be summed per order first. The contract states the field but nothing in the repository performs that step. A load step for it is needed before the contract can run on a customer's raw tables.

8. **A boolean filter was being turned into a number (found by clicking through, fixed here).** On the local web screen the confirm prompt read "is cancellation equals 0.0". In pydantic 2.6 a union written `str | int | float | bool` writes `False` and `True` as `0.0` and `1.0` in JSON mode, and the runtime carries intents and contracts that way, so a boolean filter reached the compiler as a number (DuckDB accepts that; Postgres and Databricks would not). The union order is now `bool | int | float | str` in the five contract modules (semantic, intent, answer, artifact, data plane), with a test that fails on the old order. The five-setup reports were rerun on the fixed code and are unchanged.
9. **The confirm prompt had to say what the metric always applies.** It said "with no filter" for a metric that always leaves out cancellation lines. It now says "always limited to: is cancellation equals False; with no other filter, no time period and no sort".

## Three more things done (2026-11-28, same approval)

**The Olist `payment_total` step.** `reference_stack/olist_prepare.py` performs the step the certified contract assumed: payments summed per order first, written to DuckDB Parquet and checked against plain-Python numbers from the CSVs (99,441 orders; 99,440 with a payment; one order with none stays in with no total; total paid 16,008,872.12, equal). The same step is available as a `CREATE VIEW` for Databricks or Snowflake (dry-run text; creating it live needs its own approval).

**A live model for the local mode.** `--live-model` on `e2e_local`, and `e2e_run ... record`, read the provider from the environment's settings (Azure OpenAI, or an OpenAI-compatible endpoint), never from a flag. What leaves the computer is the product's prompt (the certified vocabulary and the question), never a row or a value from the data. It is tested with a fake client and has **not** been run against a real provider: it needs your credentials.

**Two contract drafts for your review**, each with a `REVIEW.md` of the decisions you would make before certifying anything (`semantic_registry_drafts/`):

| Draft | Answerable, careful user (D) | Habitual user (E) | What it shows |
|---|---|---|---|
| Online Retail II draft 2 (adds sales invoices, product, `customer_id` restricted) | **13 of 13** | 13 of 13, **0 wrongly answered** | Classifying `customer_id` restricted keeps it out of the model's prompt, so a model that follows the vocabulary cannot ask for it. **That alone was not enforcement** (corrected 2026-11-28): an intent that filtered on it directly was still answered (77,556.46), as a domain-expert review pointed out and a probe confirmed. The compiler now refuses a restricted field as a filter or a grouping, whatever the intent's source; it stays allowed as the measure of a certified aggregate such as the customer count. Top products include `Manual` and `DOTCOM POSTAGE`: a decision for you |
| Synthetic food delivery over the new `orders_clean` view (draft) | **17 of 17**, 0 wrong numbers | 17 of 17, 1 wrongly answered | Cuisine from the restaurant's own value and months in local time: the two planted defects are gone from the answers |
| The same questions against the owner's **certified** `orders_current` contract | 8 of 13, **5 wrong numbers** | 8 of 13, 5 wrong, 1 wrongly answered | The certified contract answers cuisine and month questions wrongly on this data |

**What the certified `orders_current` contract does today (tier S).** Its `cuisine` dimension reads the order-level copy, which carries the planted spelling drift: "orders for pizza" is 10 (the model guessed the lowercase value) or 170 (the exact spelling), against 200 in the key; sushi 22 against 676. Its only time dimension is `order_ts` in UTC, so months are wrong by a few orders each (January 2025: 865 against 873; July 811 against 817; December 872 against 876). The product answered the certified columns faithfully; the columns are the problem. This affects a contract you already certified (counts and eight dimensions), so it is a finding for you, not a defect in the harness.

**The fix, built offline: a new view, not a change.** `orders_clean` is layered on `orders_current` (loader option `--clean-view-only`, dry-run only): cuisine and restaurant name from `restaurants`, and `order_local_ts` in each city's time zone, checked on DuckDB against the answer key (12 cuisines, 12 local months, 9,995 unique rows). `orders_current` and its certified contract are untouched, because a certified meaning lives in its view. A new draft contract over it offers one time dimension, in local time. Creating `orders_clean` in the warehouse needs an approval that names it; certifying the new contract is yours.

What is still refused or wrong for a habitual confirmer: refunds, net value and reversal rows need the reversal rows the views leave out; a reversal-rows question returns a confident `0` because the view has none. A model that is not shown stored values must guess a filter value's casing; the clean view makes that guess safe for cuisine, but case-insensitive matching or an offered value list is a product choice. Average invoice value stays refused: the compiler does not support ratio metrics yet.

## Run it yourself, locally

```bash
cd services/analytics-api
PYTHONPATH=.:../.. python3 -m reference_stack.e2e_local retail --data <dir with online_retail_ii.parquet> --replies reference_stack/e2e_recorded/retail_replies.json --synonyms reference_stack/e2e_recorded/retail_synonyms.json --web
```

It starts the real governed routes over DuckDB on 127.0.0.1:8090 and the web screen on 127.0.0.1:5174 (S6 and the coverage check on). Open Governed, paste the token from `.local-stack/e2e-token.txt` (throwaway, this process only), and ask one of the listed questions. The model replays recorded replies for those questions and refuses anything else; add Azure OpenAI credentials for a live model in a later step. `--selftest` asks one question, confirms it, checks the number against the independent key, and stops. The recorded replies and synonyms come from the stand-in agents; regenerate them with `e2e_run ... prompts` and an agent as described in the module docstrings.

## Not shown

A real language model's choices, real users (the careful and habitual users are scripted), other contracts, any warehouse other than DuckDB, and certification: the Retail contract is a fixture and nothing here certifies anything. Olist figures are for internal use only.

## What this opens

The same questions and keys can be run on Databricks unchanged, once the same data is loaded there (a separate approval, with the Retail and Olist tables). Decisions that are the owner's: enabling S6 for the sandbox tenant; the business vocabulary for "revenue", "invoices" and "units" in a certified contract; cost bounds per connection; whether a filter on a confidential field may be answered.

## Ratio metrics and cost bounds (2026-11-28)

**Ratio metrics.** The compiler now supports a ratio of two plain metrics that share one set of required filters (`SUM(x) * 1.0 / NULLIF(COUNT(DISTINCT y), 0)`; a zero denominator is NULL, never an error). On the real Online Retail II data, average invoice value (sales amount over sales invoices) comes out at 459.10 through the governed path, equal to the independent number. A ratio whose two sides need different filters (a refund rate: refunded orders over all orders) and a ratio of ratios stay refused: they need conditional aggregation, which this compiler does not do. Adding the metric to a contract is a new certified definition and is yours to decide.

**Cost bounds are settings.** `ANALYTICS_RUN_MAX_COST_UNITS` (the run budget) was already a setting; the gateway's own limit on one statement's estimated cost is now `ANALYTICS_EXECUTION_MAX_COST_UNITS`. Both defaults are unchanged (10,000 and 1,000,000), so no deployment changes behaviour. The bounds are per deployment, not per connection: a per-connection value needs a column on the connection record, which is a schema change and your decision. The value to use for a deployment that serves million-row tables is also yours.

## After the cuisine withdrawal (2026-11-28)

On the owner's decision the certified `cuisine` dimension is withdrawn from all three certified synthetic contracts (new versions `2026-11-28`). The same questions against the certified contract now give 8 of 11 answerable questions correct, **3 wrong numbers** (the months in UTC: January 865 against 873, July 811 against 817, December 872 against 876) and the two cuisine questions refused as a named gap, where before there were 5 wrong numbers. The months stay a few orders off until `orders_clean` is created and certified; the dry-run review is `docs/design/ORDERS_CLEAN_DRYRUN_REVIEW.md` (no mismatch in 9,995 orders against Python's `zoneinfo`, 21 orders with no restaurant, the Databricks time-zone function still to be checked live).

## Restricted fields are enforced in the compiler (2026-11-28)

A restricted field used to be hidden from the model's prompt and nothing more; the policy layer did not stop an intent that filtered on one. `app/compiler/postgres.py` now refuses a filter or a grouping on a restricted field. The run fails closed with no number (today as a generic failed run; a clear refusal message is a follow-up). Tests: `tests/test_compiler_restricted.py`.

## DuckDB-complete work (2026-11-28)

- **Known values.** A text field a categorical dimension reads can carry its profiled values (up to 50). The model is shown the exact stored spelling; a requested value is matched after case and whitespace are normalised, never fuzzily; a value that is not in the list is refused as "not found" instead of answering 0. Two spellings that differ only by case or whitespace stop the list from being made, which is how the profiler finds the planted cuisine defect by itself: on `orders_current` it reports 60 distinct values where the answer key has 12 (`Salads`, `SALADS`, `Salads `, `salads`) and refuses to list it; on `orders_clean` it lists exactly 12. On the certified clean contract, "orders for pizza" is 200, equal to the key, whether the model writes `Pizza`, `pizza`, `PIZZA` or ` pizza `; `Klingon` is refused, not answered with 0.
- **Clear refusals.** A restricted field used as a filter or grouping, a value that is not found, and a ratio the compiler cannot do now refuse with a reason a person can read, where a failed run said only that it failed.
- **Retail metrics.** `goods_sales` (leaves out 26 reviewed non-goods stock codes; 20,110,181.02 against 20,813,918.43 of total sales; equal to an independent rule written the other way round) and `average_invoice_value` (459.10) run through the governed path on the real data and equal their independent numbers.
- **Certified for DuckDB only:** `food-delivery-orders-clean` (17 of 17 answerable questions correct, 13 of 13 refusals held, one confident zero for a habitual confirmer, flagged by the empty-match note) and `online-retail-ii`. They are in registry roots of their own, served nowhere, and certified on the owner's instruction and the domain expert's advice, not on a per-definition reading; either can be reversed. "Revenue" is not defined.
- **Real-model run:** not run (needs your credentials). The protocol and the repeat option (`record --repeats 5`) are in place: `docs/evaluation/real-model-run-protocol.md`.
