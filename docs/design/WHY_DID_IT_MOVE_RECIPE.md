# Proposal: a certified "why did it move" recipe (DuckDB, Online Retail II)

Status: **approved by the owner on 2026-12-05 (`compare_periods_recipe` in the program file) and built** for DuckDB and Online Retail II, additive
metrics only. Choices not separately answered were taken at the defaults below: country and product, "where the change is concentrated" wording.
Nothing here changes a contract. Code: `app/runtime/recipes.py`; endpoints `/api/v2/analytics/recipes/compare-periods` and `/plan`.
A breakdown with more values than the 1,000-row limit (Online Retail II's product) is left out and said so, never partly compared.

## What it is

Today a person asks one question at a time and must think of the follow-ups. For "why did sales fall in December?" they would ask the
December total, the November total, then a breakdown by country, by product and so on, and subtract in their head.

A **recipe** is a fixed, named procedure that runs a small set of questions the product already answers, each through the normal
governed path (validated intent, deterministic compiler, policy checks, evidence), and then puts the pieces side by side. No model
writes SQL and no model picks the steps. A model may help read the user's question into "which metric, which two periods"; that
reading goes through the same "I read this as ..." confirm step as any other question.

## One recipe to start: "Compare two periods"

Input (confirmed by the person): one certified metric, a period, and the period to compare with (the one just before it, by default).

Steps, all existing capabilities:

1. The metric for each period (two ordinary governed answers).
2. The change, in the metric's unit, and as a share of the earlier period. Plain arithmetic on the two verified numbers.
3. The same metric for both periods by each certified dimension (country, product, invoice date), one governed answer per dimension and period.
4. For each dimension, the rows that moved most, as a change and as a share of the total change. Only rows, never causes.

Output: the numbers above in one answer, each cited to the governed answer it came from, plus a plain sentence such as "The fall is
mostly United Kingdom." It says where the change is concentrated. It does not say why people bought less; the data cannot.

### Worked example (computed by a separate query over the data, not by the product)

Sales amount, cancellations excluded, Online Retail II:

| | November 2010 | December 2010 | Change |
|---|---|---|---|
| Sales amount | 1,470,272.48 | 1,262,598.79 | -207,673.69 (-14.1%) |

Biggest movers by country, December against November:

| Country | Change | Share of the drop |
|---|---|---|
| United Kingdom | -122,230.72 | 59% |
| Netherlands | -27,081.66 | 13% |
| Australia | -16,595.52 | 8% |
| EIRE | -15,715.27 | 8% |

The data's last record is on 23 December 2010, so December is a **partial month**. A recipe must say so, and must not present
"December fell 14%" as a plain finding. This is the same limit the time-series chart already warns about.

## What it must refuse or say

- A period with no data, or where the earlier period is zero (no percentage).
- A metric whose contract does not name the dimension (no breakdown for it).
- Ratios and distinct counts: the change in an average or a distinct count is not the sum of the changes by row, so "share of the
  drop" would be wrong. The first version covers additive metrics only (the sums and counts of invoice lines).
- Any "because". Wording stays at "where the change is concentrated".
- A latest period that is only partly covered: always flagged.

## Why this is safe to build on what exists

- Every number comes from a governed answer with its own evidence, filters and limits (including the metric's built-in ones). The
  recipe adds only subtraction and ranking of those.
- Policy and cost checks apply to every step. The recipe's cost is the sum of its steps; with today's default bounds the grouped
  steps are refused on Retail (decision 2 in `docs/evaluation/owner-decisions.md`), so the cost bounds need setting first.
- The confirm step shows the person the metric and both periods before anything runs.

## How we would know it works

1. A key computed outside the product (like the table above) for several metric and period pairs on Online Retail II, compared with
   the recipe's output to the cent.
2. A check that the pieces add up: the movers' changes plus "all other rows" equal the total change.
3. Refusal cases above, each with the exact message.
4. Recorded replies for the interpretation step, so it runs without a live model, like the existing click-through.

## Decisions for you

1. Approve building this recipe (a new certified behaviour), DuckDB and Online Retail II only, additive metrics only.
2. Wording: is "where the change is concentrated" the right claim, with no causes?
3. Dimensions: all certified ones (country, product, invoice date), or country and product only.
4. Order: the open items before it are "revenue" vocabulary, the cost bounds and the pilot. The recipe depends on the cost bounds
   and is worth more once people can phrase questions.

## Not in this proposal

Free-form "analyze this" questions, causes, forecasts, Databricks or Snowflake, and any change to the certified contracts.
