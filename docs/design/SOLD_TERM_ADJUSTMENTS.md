# "Sold" still counts adjustment and fee lines: measurements and options

Status: **decided.** The owner adopted option (a) on 2026-12-12 ("Yes, adopt all"; program file `sold_term_option_a_v4`). It is
certified as contract version 2026-12-12 (`semantic_registry_online_retail/contracts/online-retail-ii-v4.json`, built by
`reference_stack/online_retail_contract.py`); version 2026-12-08 is unchanged. The standard evaluation runs on version 2026-12-12, with
the keys S01 3.3394, S03 4,895 and S20 2.7099 and the matching recorded replies. The text below is the proposal as it was written.

## The problem

The certified term `sold` (version 2026-12-08, program file `retail_sold_definition`) is: not a cancellation, quantity above
zero, and line amount above zero. Its own meaning text says "bad-debt adjustments are not sold". But stock code `B` (bad-debt
adjustment) passes all three conditions, and so do fees, manual adjustments and test rows. The contract already certifies a
`merchandise_lines` filter that excludes 26 non-goods codes, and `goods_sales` uses it. `sold` doesn't.

## Measurements

Real data: the converted Online Retail II Parquet, 1,067,371 lines (equals the loader's oracle count). DuckDB queries, run on
2026-12-11.

Today `sold` covers 1,041,670 lines, £20,972,594.57 and 11,420,305 units. Of these, 4,649 lines, £862,413.55 (4.1%) and
17,634 units (0.15%) come from 21 of the 26 non-goods codes. The other 5 codes (C3, CRUK, GIFT, gift_0001_60, gift_0001_90)
have no sold lines.

| Code | What it is | Lines | Amount (£) | Units | Avg price (£) |
|---|---|---:|---:|---:|---:|
| M | manual | 876 | 340,716.28 | 10,050 | 33.90 |
| DOT | dotcom postage | 1,436 | 322,657.48 | 1,436 | 224.69 |
| POST | postage | 1,886 | 127,597.42 | 5,461 | 23.37 |
| AMAZONFEE | Amazon fee | 4 | 34,009.13 | 4 | 8,502.28 |
| C2 | carriage | 272 | 13,676.00 | 273 | 50.10 |
| B | bad-debt adjustment | 1 | 11,062.06 | 1 | 11,062.06 |
| ADJUST | adjustment | 36 | 8,897.93 | 36 | 247.16 |
| ADJUST2 | adjustment | 3 | 731.05 | 3 | 243.68 |
| BANK CHARGES | bank charges | 35 | 534.24 | 35 | 15.26 |
| D | discount | 5 | 397.89 | 196 | 2.03 |
| TEST001, TEST002 | test rows | 10 | 226.00 | 51 | |
| S | samples | 3 | 136.85 | 3 | 45.62 |
| m | manual | 5 | 15.05 | 5 | 3.01 |
| gift_0001_* (7 codes) | gift vouchers | 77 | 1,756.17 | 80 | |

Under option (a), sold lines total exactly the certified `goods_sales`, £20,110,181.02. There are no sold lines with an empty
stock code.

### Which S2 keys would change

These are the S2 standard-eval keys computed in `reference_stack/e2e_standard_eval.py` and recomputed in DuckDB. Prices are the
mean unit price per line.

| Case | Key | Today | (a) goods only | (b) true adjustments only |
|---|---|---:|---:|---:|
| S01 average unit price sold | `avg_unit_price_sold` | 4.0767 | **3.3394** | 4.0240 |
| S03 distinct stock codes sold | `stock_codes_sold` | 4,916 | **4,895** | 4,909 |
| S20 average unit price sold in Germany | `germany_avg_price` | 3.5953 | **2.7099** | 3.5881 |
| S04 countries sold to | `countries_sold` | 43 | 43 | 43 |
| S14 top 5 codes by units, 2011 | `top5_codes_units_2011` | 23843, 23166, 22197, 84077, 85099B | same | same |
| S05 / S29 alternative keys | `max_qty_sold`, `units_22423_sold` | 80,995 / 27,577 | same | same |
| S30 average price of 85123A | `avg_price_85123A` | 3.0749 | same | same |
| S16 | `top_code_avg_price` | already applies the merchandise filter (program file `standard_eval_s11_s16_s30_fixes`) | same | same |

The recorded stand-in replies for S01, S03 and S20 (`reference_stack/e2e_recorded/standard_eval_online_retail.json`) would need
the same condition, so recorded runs keep scoring correct. **F1 isn't affected**: the F1 pattern keys are over the synthetic
food-delivery star schema, which has its own "items sold" (not cancelled) and doesn't use this contract. No certified metric
changes in any option: `units_sold`, `sales_amount` and `goods_sales` keep their definitions. The standard path's prompt renders
the term from the certified contract (`app/context/registry_context.py`), so certifying a new version would add
`stock_code NOT IN (...)` to the prompt's `sold` line automatically. The prompt version doesn't need to change.

## Options

**(a) Add `merchandise_lines` to `sold`.** This is the recommended option.
- Numbers: sold amount falls by £862,413.55 (4.1%) and equals `goods_sales`. Units fall by 0.15%.
- Existing answers and keys: S01, S03 and S20 change. Their keys and recorded replies change together, and the live runs before
  and after the change can't be compared on those three.
- Synonym behaviour: "sold" means goods sold. That is what the meaning text and the S16 key already assume, and it uses one
  reviewed code list instead of a second one.

**(b) Exclude only true adjustments (B, ADJUST, ADJUST2, BANK CHARGES, AMAZONFEE, TEST001, TEST002), and keep postage, carriage,
manual, discount, samples and gift codes.**
- Numbers: 89 lines and £55,460.41 leave `sold`.
- Existing answers and keys: S01, S03 and S20 still change, but by smaller amounts.
- Synonym behaviour: postage (POST, DOT, £450k) still counts as "sold", and so does M, which the contract's own notes call a
  manual adjustment (£340,716.28). It needs a new 7-code filter that differs from the certified 26-code list. Someone would have
  to review which codes are "true adjustments", and the line between them is blurry: is M an adjustment, is a discount sold?

**(c) Keep `sold` as it is and reword the meaning text** to say that adjustment, fee and postage lines with a positive amount
count as sold.
- Numbers, answers and keys: nothing changes.
- Synonym behaviour: "items sold" keeps including a £11,062 bad-debt line and £34,009 of Amazon fees. Answers like S01's average
  price stay inflated (4.08 against 3.34 for goods). S16 already had to add the merchandise filter by hand for this reason.

**Recommendation: (a).** It uses a list that is already certified and reviewed. It makes "sold" agree with its stated meaning and
with `goods_sales`. It is a one-line change to the term. The cost is new values for three S2 keys.

## What the owner would decide

1. Pick (a), (b) or (c). Under (b), also approve the list of adjustment codes.
2. If (a) or (b): certify a new dated contract version (it would be `online-retail-ii-v4.json`, built by
   `reference_stack/online_retail_contract.py`, with versions 2026-11-28 to 2026-12-08 unchanged). Also decide whether the
   standard evaluation moves to it.
3. If the evaluation moves: approve changing the S01, S03 and S20 keys and their recorded replies (the values in the table
   above), and accept that those three can't be compared with earlier live runs.
4. Unchanged and not decided here: `units_sold` still counts every sales line, including non-goods and zero-price lines.
   Aligning it remains an open recommendation of the business-analyst review.

## What was and wasn't verified

- **Run:**
  - the DuckDB measurements above;
  - the draft file loads as a `SemanticRegistryDocument` with lifecycle `draft`;
  - it differs from version 2026-12-08 only in the term, its status and scope text, the version, and the lifecycle;
  - the full test suite and ruff (results in the PR).
- **Not run:**
  - the standard evaluation against the draft;
  - the prompt rendered from the draft. That the term would carry `stock_code NOT IN (...)` comes from reading the renderer;
    I didn't run it.
  - No live model run was made.
