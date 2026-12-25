# Should `units_sold` match the certified word "sold"?

Status: **Options for the owner's decision. Nothing here is approved or certified.** Written 2026-12-14. This is a human gate: record any answer in `docs/execution/enterprise-analytics/agentic-data-stack-program.yaml` in the owner's words. No contract, key, test or program entry was changed by this note.

## The difference today

The program entry `sold_term_option_a_v4` (approved 2026-12-12) made the certified word **sold** mean goods only, and ended with: "Follow-up for the owner: whether units_sold should align." That is this question.

| | Certified term "sold" (contract version 2026-12-12) | Metric `units_sold` (same version) |
|---|---|---|
| Not a cancellation (`sales_lines`) | yes | yes |
| Quantity above zero | yes | **no** |
| Line amount above zero | yes | **no** |
| Goods only (`merchandise_lines`, 26 codes out) | yes | **no** |
| Defined in | `terms.sold` | `metrics[units_sold]`, required filter `sales_lines` only |

So `units_sold` is the sum of `quantity` over every line that is not flagged a cancellation. The contract's scope text says so on purpose: "the units_sold metric keeps its own definition (sales lines)".

## What the difference is worth

Computed on 2026-12-14 with DuckDB on the converted Online Retail II Parquet (1,067,371 lines, the full dataset), applying the contract's own filters. It is a read-only query; nothing was written.

| Measure | `units_sold` today | Same with the "sold" rules | Change |
|---|---:|---:|---:|
| Lines | 1,047,877 | 1,037,021 | -10,856 |
| Units | 11,099,484 | 11,402,671 | **+303,187 (+2.7%)** |
| Amount (`sales_amount` vs sold lines) | £20,813,918.43 | £20,110,181.02 | -£703,737.41 |

Units go **up**, not down, because the two rules pull in opposite directions:

- **Negative-quantity lines that are not flagged cancellations** (write-offs, damages and similar) are in `units_sold` and out of "sold": 3,457 lines, -573,085 units.
- **Zero-or-negative-amount lines with a positive quantity** (mostly zero-price) are also in `units_sold` and out of "sold": 2,750 lines, +252,264 units.
- Together those are 6,207 lines and a net of -320,821 units. Of them, 6,151 lines (net -322,934 units) are goods and 56 lines (net +2,113 units) are non-goods codes.
- **Non-goods codes with a positive amount** (postage, manual, fees and so on) are in `units_sold` and out of "sold": 4,649 lines, 17,634 units. This matches the 21-code, £862,413.55 figure in `SOLD_TERM_ADJUSTMENTS.md`.
- Check: 11,099,484 + 573,085 - 252,264 - 17,634 = 11,402,671.

Other numbers, same method:

| Question | Today (`units_sold`) | With "sold" rules |
|---|---|---|
| Units in 2010 | 5,573,623 | 5,757,579 |
| Units in 2011 | 5,095,755 | 5,218,354 |
| Top 5 stock codes by units, 2011 | 23843, 23166, 22197, 84077, 85099B | same five, same order |
| Units of 85099B in 2011 | 46,326 | 46,323 |
| Units of stock code 22423 | 27,232 | 27,577 |
| Largest quantity on one line | 80,995 | 80,995 |
| Top product by units | WORLD WAR 2 GLIDERS ASSTD DESIGNS, 110,249 | same product, 110,138 |
| Average units per line | 10.59 | 11.00 |

The top-5 list is the same either way. Totals and per-code figures move by up to a few percent.

## Eval keys that touch this

From `reference_stack/e2e_standard_eval.py` and `reference_stack/e2e_online_retail.py`. I read them; I did not re-run any eval.

- **S14** (top 5 codes by units, 2011): the key is the "sold" reading and already accepts the `units_sold` reading as an alternative (`top5_codes_units_2011_sales_lines`). Both give the same five codes, so S14 would not change under any option.
- **S05** (largest quantity on one line): key is sales lines, alternative is sold. Same value, 80,995.
- **S29** (units of 22423): key is sales lines (27,232), alternative is sold (27,577). Under an alignment option the key and alternative would swap or merge.
- **R06 "How many units have we sold?"** and **R13 "Which product sold the most units?"** (certified-path set): keys are sales lines (11,099,484 units; the top product above). Under option B they would change to 11,402,671 and the same product with 110,138.
- S01, S03, S20 and S16 are unaffected: they depend on the "sold" term, which does not change here.
- The recorded replies for the certified runs (`reference_stack/e2e_recorded/`) name `units_sold` and would need regenerating under B.

## Options

**A. Leave `units_sold` as it is and document the difference.**
- Numbers: none change.
- Keys and tests: none change.
- Certify: nothing. Wording only: say in the contract's metric note and in the product's help text that `units_sold` is net units on non-cancellation lines (including write-off lines and non-goods codes), and that "sold" has a narrower meaning. This is a text edit; if the contract text changes it still needs a new dated version, so it would ride along with the next version.
- Cost: a person who asks "how many units did we sell?" can get 11.10 million from the certified metric, while the word "sold" means 11.40 million. Both are correct under their own definition; the gap is 2.7%.

**B. Align in a new dated contract version.** Add the "sold" filters (`positive_quantity`, `positive_amount`, `merchandise_lines`) to `units_sold`, or define it from the term.
- Numbers: units 11,099,484 to 11,402,671; units for 22423 27,232 to 27,577; R06 and R13 change as above. Unit counts then match what "sold" returns on the standard path.
- Keys and tests: R06, R13, S29 (key) change, and S05 and S14 alternatives become redundant. Recorded replies and `test_e2e_duckdb.py`, `test_semantic_unit.py` and `test_compiler_analysis.py` expectations that mention `units_sold` need review. Live-run comparisons before and after cannot be compared on those cases.
- Certify: a new dated version (like v4 was), with the owner's recorded approval. Version 2026-12-12 stays unchanged.
- Cost: negative-quantity lines stop reducing the count, so "units" is gross of write-offs. That is a real meaning change, not only a filter alignment, and it should be a deliberate choice.

**C. Rename instead of aligning.** Keep the calculation, change the name and synonyms so it no longer reads as "sold" (for example `net_units_on_sales_lines`), and leave "sold" to mean the narrower thing.
- Numbers: none change.
- Keys and tests: the metric id changes, so every place that names `units_sold` changes (the files listed above, retrieval corpus `m7/retrieval-corpus-v1.json`, recorded replies); values stay the same.
- Certify: a new dated version with the new id, synonyms and descriptions.
- Cost: the largest edit for no number change; retrieval and recorded runs need regenerating. It removes the clash in wording without picking a side on what counts.

## Not covered

- I did not check which of A, B or C the live model finds easier; there is no live run behind this note.
- The F1 pattern set is on a separate synthetic schema and does not use this contract.
- Numbers were computed once, locally, by a script that applies the contract's filters; they were not cross-checked against a governed-path run.
- I have no recommendation on the business meaning of write-off lines (whether net or gross units is wanted). That is the owner's call and decides between A and B.
