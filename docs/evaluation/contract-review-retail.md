# Domain-expert review (agent): retail contract

> Advice for the owner, written by a Claude agent acting as a domain expert on 2026-11-29. It certifies nothing and replaces no human review. The agent ran read-only queries on the data and did not open the answer keys. I have read the findings but have not re-run its queries; check anything you rely on.


Data checked: 1,067,371 lines, 53,628 invoice numbers, 2009-12-01 to 2011-12-09 12:50 (December 2011 is a partial month). Queries were read-only DuckDB over the Parquet file. The oracle and answer keys were not opened.

## Facts that drive the ratings

- `is_cancellation` is exactly "invoice starts with C": 19,494 lines, all negative amounts except 1 line with quantity>0 (amount +373.57).
- Non-cancellation lines: 1,047,877 lines, amount 20,813,918.43.
  - 3,457 have negative quantity and zero amount. They are write-offs and checks ("damages", "check", "?", mostly null description). Net -573,085 units.
  - 6,202 have zero amount. That includes 2,745 with positive quantity and zero price (2,696 of them goods).
  - 5 have negative amounts, all stock code B "Adjust bad debt" on invoices starting "A" (-158,676 net).
- Non-goods codes (26-code list): non-cancel net +701,981 (POST, DOT, M, AMAZONFEE, C2, ADJUST are the big ones); cancellation side -800,112 of the -1,526,668 total. So about 52% of cancellation value is non-goods (AMAZONFEE, M, BANK CHARGES, B).
- Goods-only: sales 20,110,181; cancellations -726,556.
- Customer id is null on 242,257 sales lines (23%) worth 3.07M (2.68M goods), and on 750 cancellation lines worth -431,531. Null-customer lines are not in `customers`.
- Country: one country per invoice, no nulls, all 43 values are in `known_values`.
- Description: 4,382 nulls, 5,655 spellings that collapse to 5,631 after case and trim. 301 descriptions map to more than one stock code, and one stock code has up to 9 descriptions.
- Remaining non-merchandise-looking codes not in the exclusion list: DCGS* (Dotcomgiftshop goods, about 1.2k in total), PADS (0.017), SP1002. All immaterial and arguably real goods.

## Metrics

| Metric | Plain meaning | Rating | Notes |
|---|---|---|---|
| sales_amount | Sum of quantity x price on non-C lines, everything included | Sound with caveat | 20.81M. Includes postage, DOT, manual, Amazon fees, bad-debt adjustments (-158k), test and gift rows. It is "invoiced amount before returns", not goods. Contains sales that were later cancelled (for example 168k "PAPER CRAFT, LITTLE BIRDIE" on 2011-12-09 and 77k on 23166, both reversed by a C invoice). |
| cancellation_amount | Sum of C-line amounts (negative) | Sound with caveat | -1.53M. Mixes goods and non-goods and has no goods-only twin, so it cannot be netted against `goods_sales` on a like-for-like basis. Includes 750 null-customer lines (-431k). A cancellation dated in a later period than its sale is not matched to it. |
| units_sold | Sum of quantity on non-C lines | Sound with caveat | 11.10M, but it includes -573,085 units of write-off lines (zero amount), plus postage and manual "units". Goods-only units would be 11.08M. The name implies goods sold; the value is net of write-offs. |
| invoice_lines | Count of all lines | Sound | Row count, no filter, 1,067,371. |
| distinct_invoices | Distinct invoice numbers including C and A | Sound with caveat | 53,628 = 45,336 sales + 8,292 cancellation invoices. A "distinct invoices" question is likely to mean sales invoices; the A-prefixed bad-debt invoices (6) are counted. |
| customers | Distinct non-null customer ids over all lines | Needs a decision | 5,942 over all lines vs 5,881 on sales lines. It counts customers who only appear on cancellation lines and ignores 23% of sales lines (guests/unattributed). Also the underlying `customer_id` is `restricted` but the metric's policy is `internal` with no allowed groups, so the aggregate is exposed at a lower classification than its source. Owner should confirm that is intended, and whether the metric should require `sales_lines`. |
| goods_sales | Sales-line amount excluding the 26 non-goods codes | Sound with caveat | 20,110,181. Filter works: B, AMAZONFEE, POST, DOT, M etc. removed; the list is the accepted one. Caveat: still includes zero-price goods lines (no effect on the sum), DCGS/PADS/SP1002 (immaterial), and sales later cancelled. Case-sensitive list, so `m` and `M` are both needed (and present). |
| sales_invoices | Distinct invoices with at least one non-C line | Sound with caveat | 45,336. Includes 5,254 invoices whose total is exactly 0 (zero-price or write-off only) and the 6 A invoices, so it overstates "orders that earned money". Goods-only invoices would be 44,749. |
| average_invoice_value | sales_amount / sales_invoices | Sound with caveat | 459.10. Numerator includes non-goods and bad-debt credits, denominator includes zero-value invoices; goods-only equivalent is 449.40. The note already says postage is included. A user may read it as "average order value", which it only approximates. |

## Dimensions

| Dimension | Rating | Notes |
|---|---|---|
| country | Sound with caveat | One country per invoice, all 43 values listed. Quirks a business reader will not expect: "EIRE" (Ireland), "RSA", "Channel Islands" (not UK), "European Community", "West Indies" and "Unspecified" (756 lines). UK is 85% of sales, so rankings outside the UK need care. There is no UK vs export grouping. Customer location is the invoice's billing country, not delivery. |
| invoice_date | Sound with caveat | Timestamp at minute precision, no time-zone ambiguity found. First and last months are partial (2011-12 ends on 9 December, so month-over-month and year-over-year for December 2011 will mislead). Fiscal vs calendar year is not defined. A sale and its later cancellation fall in different periods. |
| product | Needs a decision | Defined on `description`, not `stock_code`. Descriptions are free text: case/whitespace variants (20 collapsing groups), 4,382 nulls, and write-off text ("damaged", "check", "?", "Manual", "mailout") is mixed in with product names. 301 descriptions span several stock codes, so a product total can silently combine different items or split one item. `stock_code` is in the contract as a field but not exposed as a dimension. Owner should choose: expose stock_code (stable), keep description with a stated cleaning rule, or both. The contract's own profiling note says the data needs cleaning first. |

## Required filters

| Filter | Rating | Notes |
|---|---|---|
| sales_lines (`is_cancellation = false`) | Sound with caveat | Matches "invoice not starting C" exactly. "Sales" is generous: it keeps zero-price lines, negative-quantity write-offs, bad-debt A invoices and non-goods codes. |
| cancellation_lines (`is_cancellation = true`) | Sound with caveat | Matches C-prefixed invoices. One C line has positive quantity and amount (+373.57), harmless. These are returns, cancellations and fee reversals combined; they cannot be told apart. |
| merchandise_lines (`stock_code not_in` 26 codes) | Sound with caveat | Excludes what it names (verified by amounts per code). Because it is a literal list, any new non-goods code in future data is silently counted as goods. Not applied to cancellations by any metric. |

## Restricted fields

| Field | Rating | Notes |
|---|---|---|
| customer_id (restricted) | Sound with caveat | Right to restrict it: it identifies customers. See `customers` above for the policy-classification mismatch. No customer dimension is defined, which is consistent with the restriction. |
| All others internal | Sound | `description` and `stock_code` are not personal. Country is fine. Nothing else looks sensitive. |

## "Revenue" (not defined; options only)

A business person asking "revenue" most plausibly means one of:

1. Net sales to customers for goods = goods sales minus goods returns. The contract can give gross goods sales (20.11M) but not goods-only returns (cancellations are all-lines), so a clean net figure cannot be produced.
2. Gross invoiced sales = `sales_amount` (20.81M). Matches a literal "what we invoiced", but includes postage, fees and bad-debt credits.
3. Gross goods sales = `goods_sales` (20.11M). Closest to "product revenue".
4. Net invoiced = `sales_amount` + `cancellation_amount` (19.29M). Two separate queries, not one governed number; only meaningful over whole-period totals.

Leaving it undefined is reasonable; the owner would need to choose between 2/3 and whether a net metric is wanted.

## Questions the contract cannot answer, or would answer misleadingly

- Net revenue or return rate by month/product: cancellations are not matched to the original sale or period, and `cancellation_amount` includes fees.
- Revenue (or anything) per customer, top customers, repeat purchase, new vs returning, customer lifetime: no customer dimension; 23% of sales have no customer.
- Average order value on goods only; orders count that ignores zero-value or fee-only invoices.
- Margin or profit: no cost field.
- Units by product: includes write-offs and the dimension is description-based; "top products by sales" mixes variants and may surface non-goods descriptions (for example "Manual", "DOTCOM POSTAGE") because `product` does not carry the goods filter unless `goods_sales` is used.
- Postage / shipping income, Amazon/eBay channel mix: non-goods codes are filtered out of the one goods metric and not separately reported.
- Year-over-year or December comparisons: partial first/last months; 2009 is only December.
- Sales vs cancellation counts by invoice (`distinct_invoices` mixes both; `sales_invoices` includes zero-value invoices).
- Anything by region group, UK vs export, or currency: not defined (all amounts assumed GBP).
- Wholesale vs retail customer type: not in the data.

## Tally

Rated "wrong": 0. Rated "needs a decision": 2 (`customers`, `product`).
