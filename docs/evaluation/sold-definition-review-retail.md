# Business-analyst review (agent): the word "sold"

> Advice for the owner, written by a Claude agent acting as a retail business analyst on 2026-12-08. It certifies nothing and replaces no human review. The agent ran read-only DuckDB queries on the Parquet file and did not open the answer keys (oracle, e2e_recorded, e2e_standard_eval.py).

**Verdict: Endorse with changes.** "Not a cancellation and quantity above zero" is the right core, but it still counts 2,745 free stock-correction lines and 6 bad-debt adjustments as "sold", and it now disagrees with the certified `units_sold` by 573,085 units.

## Facts (non-cancellation lines unless stated)

1. What the quantity rule removes:
   - quantity = 0: none (0 lines).
   - quantity < 0: 3,457 lines, -573,085 units, amount exactly 0.00. All on normal numeric invoices (2,728 start "5", 729 start "4"); 2,689 have no description. The rest read "check", "damaged", "damages", "?", "missing", "thrown away", "smashed", "given away", "unsaleable, destroyed", "incorrect stock entry", "ebay sales", "sold as set on dotcom". Median -26, minimum -9,600 units per line.
   - These are stock write-offs and corrections, not sales and not customer returns. Excluding them is right.
2. What "sold" still contains (1,044,420 lines, 11,672,569 units, GBP 20,813,918.43):
   - Zero-price lines: 2,745 lines, 252,259 units (2,696 lines are goods codes). 2,674 of them have no customer. Descriptions are mostly null, then "found", "check", "?", "wrongly coded 23343", "incorrectly credited c550456", "mailout". These are stock corrections, not free samples given to customers. 68 stock codes appear on sold lines only at price 0.
   - Bad-debt adjustments: 6 lines, stock code B, all on the only 6 A-prefixed invoices, quantity 1 each, net GBP -147,614.08 (5 negative lines -158,676.14, one positive +11,062.06). These are credit write-offs, not sales.
   - Non-goods codes (the contract's 26-code list): 4,703 sold lines, 24,755 "units", GBP 703,737 net. Largest: M "Manual" 340,716, DOT "DOTCOM POSTAGE" 322,657, POST 127,597, AMAZONFEE 34,009, C2 13,676, ADJUST 8,898. Test rows (TEST001/002) are 13 lines and GBP 226.
   - DCGS*, PADS, SP1002: about GBP 1,190 in total; real goods, leave them in.
3. Cancellations for reference: 19,494 lines, -490,992 units, GBP -1,526,667.86 (one C line has quantity +1, GBP 373.57; the term already excludes it via `sales_lines`).

## Effect of each extra exclusion on common answers

Average unit price shown two ways: simple mean of line unit price, and weighted (amount / units).

| Scope | Lines | Units | Amount (GBP) | Mean line price | Weighted price | Distinct stock codes |
|---|---|---|---|---|---|---|
| `sales_lines` (today's `units_sold` scope) | 1,047,877 | 11,099,484 | 20,813,918 | 3.901 | 1.875 | 5,298 |
| Proposed "sold" | 1,044,420 | 11,672,569 | 20,813,918 | 3.914 | 1.783 | 4,984 |
| sold, no A invoices | 1,044,414 | 11,672,563 | 20,961,533 | 4.055 | 1.796 | 4,983 |
| sold, unit price > 0 | 1,041,670 | 11,420,305 | 20,972,595 | 4.077 | 1.836 | 4,916 |
| sold, goods codes only | 1,039,717 | 11,647,814 | 20,110,181 | 3.331 | 1.727 | 4,961 |
| sold, goods and price > 0 | 1,037,021 | 11,402,671 | 20,110,181 | 3.339 | 1.764 | 4,895 |

Top products:
- By units, the top 10 codes are the same in every scope. The quantity rule moves 22197 "Small popcorn holder" from 7th to 5th (80,172 to 90,392 units). The price rule moves 85123A "White hanging heart" from 2nd (100,152) to 4th (96,147).
- By amount, under the proposed term "Manual" (M) is 2nd, "DOTCOM POSTAGE" 3rd and "POSTAGE" 9th. Only the goods filter removes them.
- By highest price, under the proposed term the top 3 are Manual (25,111), Amazon fee (13,542) and bad debt (11,062). With the goods filter the top item is a real product (84016 car flag, 1,157.15).

## Options

| # | Option | Effect | Recommendation |
|---|---|---|---|
| 1 | Exclude quantity <= 0 (as proposed) | Removes 3,457 write-off lines, -573,085 units, GBP 0 | Include in the term. Correct. |
| 2 | Also exclude unit price <= 0 | Removes 2,745 free stock corrections (252,259 units) and the 5 negative bad-debt lines; amount rises by 158,676 | Recommend. Nobody means a "found" stock correction when they say sold. Note it also drops one positive B line; option 3 handles B cleanly either way. |
| 3 | Also exclude A invoices / code B | Removes 6 lines, GBP -147,614; mean price 3.914 to 4.055 | Recommend (covered by option 4 since B is on the non-goods list, or by option 2 for 5 of 6 lines). |
| 4 | Also require `merchandise_lines` (goods only) | Removes postage, manual, fees, tests; mean price 3.914 to 3.331; top-products-by-amount becomes all real products | Recommend for the word "sold" when it is used with products, prices or units. Owner decision, because `sales_amount` keeps non-goods and would then differ from "sold" amount by 703,737. |
| 5 | Exclude DCGS / PADS / SP1002 | About GBP 1,190 | Do not exclude; they are goods. |

## Should `units_sold` and "sold" disagree?

- `units_sold` = 11,099,484; units on "sold" lines = 11,672,569. Gap 573,085 units (5.2%). By year: 3.7% (2009), 6.4% (2010), 4.0% (2011); by month between 1.5% and 16.6%.
- By product it is worse: 2,473 stock codes get a different total, and 570 codes show zero or negative `units_sold` (for example 84016 car flag -1,899 vs 19,000 sold; 23005 travel card wallet -14,417 vs 4,783).
- A user who asks "how many units did we sell" and then "which lines were sold" will get two answers that do not reconcile, and a negative units-sold figure for a product is something a business user will reject.
- Recommendation: align `units_sold` to the term (add `positive_quantity`, and price > 0 if option 2 is taken). This needs a new contract version and fresh certification of `units_sold`. Second choice: rename the current metric to something like "net units on sales lines (after stock write-offs)". Leaving it and documenting it is the weakest option.

## Common practice

- Gross sales: the value of goods invoiced to customers before returns, discounts and allowances. Net sales: gross sales minus returns, allowances and discounts. Units sold: units on customer sales transactions, often reported gross and net of returns.
- Stock write-offs (damage, shrink, count corrections) are inventory adjustments, never sales. Bad debt is a credit-loss expense, not a reduction of units or items sold. Shipping and fees charged are revenue but are not "goods sold"; most retail reporting separates them.
- Here cancellations are separate C invoices, so the proposed term is a gross concept: it keeps sales that were later cancelled (for example the 80,995-unit "Paper craft, little birdie" line on 2011-12-09, reversed the same day). That matches "gross sold", which is a valid and common reading, but it is not "net sales". The contract cannot produce a clean net figure because cancellations are not matched to their sale and include fees.
- With options 2 to 4 the term matches standard "gross goods sold". Without them it is "gross invoiced lines with positive quantity".

## Suggested wording

"A line is sold when it is a charged sale of goods to a customer: not a cancellation, quantity above zero and price above zero; cancellations are counted separately and not subtracted."

If the owner keeps the proposal as is: "A line is sold when it is on a sales invoice (not a cancellation) and its quantity is above zero; stock write-offs are not sold, and later cancellations are not subtracted."

## Open decisions for the owner

1. Add unit price > 0 to "sold" (option 2)?
2. Should "sold" be goods only (option 4), or keep postage and fees and rely on `goods_sales` for product questions?
3. Align `units_sold` to the term (new version and re-certification), rename it, or document the gap?
4. Is "sold" meant as gross (before cancellations)? If so, say "cancellations are not subtracted" in the meaning text.

## Queries run (DuckDB, read-only, `read_parquet` on the file above)

- Counts, units, amount by quantity sign on `not is_cancellation`; by invoice first character; by lower(trim(description)) for quantity < 0.
- Zero-price positive lines by goods/non-goods, by description, and null-customer count (count only).
- Rows for stock code B and A invoices; non-goods codes on sold lines, by code; other non-numeric codes not on the list.
- For six scopes: lines, units, amount, amount/units, avg and median unit_price, distinct stock_code, top 10 by units, by amount and by max price.
- Per stock code: sum(quantity) vs sum of positive quantity on sales lines; counts where they differ and where the sum is <= 0; gap by year and month.
