# Domain-expert review (agent): synthetic contract

> Advice for the owner, written by a Claude agent acting as a domain expert on 2026-11-29. It certifies nothing and replaces no human review. The agent ran read-only queries on the data and did not open the answer keys. I have read the findings but have not re-run its queries; check anything you rely on.


Data checked: tier S Parquet, view rebuilt from orders_flat with the loader's logic (latest version per order_id, no reversal rows, no test restaurant R000000, cuisine from restaurants, local time). 9,995 real orders. Status split: delivered 9,000, cancelled 591, refunded 244, partially_refunded 160. Currency: USD 7,548, GBP 1,004, EUR 1,443 (currency maps 1:1 to country). I did not open truth.json.

Rating key: sound / caveat / DECISION / WRONG.

## Metrics

| Metric | Plain meaning | Check | Rating |
|---|---|---|---|
| order_count | All real orders, every status (incl. cancelled and refunded) | 9,995 rows = 9,995 distinct order_id; versions and 404 reversal rows removed | caveat: "orders" includes 591 cancelled. A person asking "how many orders did we do" may expect completed orders. Name/description should say "all placed orders incl. cancelled". |
| delivered_orders | Orders whose latest status is `delivered` | 9,000 | DECISION: refunded (244) and partially refunded (160) orders were also delivered (all but 3 have a delivery time). "Delivered" = 9,000 but orders actually delivered = 9,404. Owner must say whether "delivered" means status-only or "reached the customer". |
| cancelled_orders | Latest status `cancelled` | 591; all have null courier, null delivery time, tip 0 | sound. (Cancelled rows keep a full non-zero total_amount, so they must be excluded from value; they are.) |
| refunded_orders | Latest status `refunded` (full refund) | 244; each has a matching negative reversal row | sound. Counts orders, not money. |
| partial_refunds | Count of orders with latest status `partially_refunded` | 160 | caveat/misread: the name reads as an amount or number of refund events. Rename "Partially refunded orders". |
| gross_value_usd | Sum of total_amount, USD only, status not cancelled | USD non-cancelled = 6,787+117+188 orders; $545,012. total_amount = subtotal + delivery fee + service fee - discount + tax + tip (0 mismatches) | DECISION. Three issues: (1) it is the customer-paid total including tax and tip, not food sales (subtotal) and not company revenue; (2) fully refunded (244) and partially refunded orders count at full original value ($13.3k + $8.4k USD, ~4%), so it is not net of refunds, and the refund amount is not available; (3) USD only, so by Country it shows only the US and silently drops 2,447 non-US orders. Name is honest ("gross", "usd") but the owner must confirm the definition of "gross value" and that excluding GBP/EUR is intended. |
| card_tips_usd | Sum of tip_amount, USD, not cancelled, payment_method=card | $24,717 | caveat: sound as named. Cash tips are never recorded (755 USD cash orders all 0). Wallet tips are recorded ($11.2k) but excluded, so "total tips" is not answerable and card tips must not be read as tips. About 47% of card orders have a 0 tip (real "no tip" cannot be told from missing). |
| delivery_minutes_total | Sum of delivery_minutes where > -1 | 45 rows hold the -1 placeholder (42 delivered, 3 refunded); 591 cancelled are null. Real values 10..105 min, median 19 | caveat: filter works (NULL > -1 is false, so nulls and -1 are dropped). Meaningless alone; only useful divided by timed_deliveries. No average metric exists. |
| timed_deliveries | Count of orders with recorded delivery time | 9,359 (9,404 non-cancelled minus 45 placeholders) | sound; same note: includes refunded orders, excludes the 45 untimed delivered. |

## Required filters

| Filter | Check | Rating |
|---|---|---|
| delivered / cancelled / refunded / partially_refunded (status equals) | Match the four status values exactly; no null or odd-cased status | sound (see delivered DECISION above) |
| not_cancelled (status != cancelled) | No null statuses, so != is safe. Keeps refunded orders in | sound with caveat: "not cancelled" is not "completed and kept"; refunds stay in. |
| usd (currency = 'USD') | Clean three-value column, no case drift | caveat: no FX conversion; EUR/GBP value is unanswerable, not zero. |
| card (payment_method = 'card') | 6,221 card orders | sound |
| timed (delivery_minutes > -1) | Excludes -1 and null (verified by counts above); 0 would be kept, none exist | sound |

## Dimensions

| Dimension | Check | Rating |
|---|---|---|
| city | 40 values, no nulls, each city in one country, no spelling drift | sound |
| country | 6 codes; currency maps 1:1 | sound (but see gross_value_usd by country) |
| platform | app 6,982 / web 1,763 / partner 1,250 | caveat: "partner" (third-party marketplace?) is not defined; owner should define it. |
| status | 4 values | caveat: it is the latest status only; no history. Grouping order_count by status is fine. |
| payment_method | card / cash / wallet, clean | sound |
| cuisine | Taken from restaurants, 12 clean values (spelling drift removed; the raw order column had 60 variants) | caveat: 21 orders have a restaurant not in the restaurants table, so cuisine is NULL for them; a cuisine breakdown sums to 9,974, not 9,995. The contract does not say this. |
| order_date (order_local_ts) | City-local time; 2,944 of 9,995 orders (~29%) fall on a different calendar day than their UTC order_ts would give | sound with caveat: the month/day axis is local, which is correct for business questions, but the raw order_ts is also in the field list (internal) and would give different days if anyone uses it. 1 order falls in 2024 local time; data is effectively calendar 2025. |

## Restricted fields

| Field | Check | Rating |
|---|---|---|
| customer_id, customer_email, courier_phone, delivery_address | Real personal-style data (id, email, phone, street address), classified restricted | sound as a classification. Caveat: no policy in the contract references them, so restriction relies on the product refusing them as dimensions or filters; nothing in the contract lets a business user answer "unique customers" or "repeat customers" (customer_id restricted, no metric). |
| courier_id (internal) | Pseudonymous id of a courier | DECISION (minor): confirm internal (not restricted) is right for a worker identifier. |
| promo_code, restaurant_name, restaurant_id, order_id | Business identifiers | sound as internal |

## Questions the contract cannot answer, or answers misleadingly

- Revenue / GMV / platform take: no metric for subtotal, fees, discounts or tax. gross_value_usd is not revenue.
- Net of refunds, refund value, refund rate in money: refund amounts are not exposed (reversal rows excluded). Order counts only.
- Average order value, cancellation rate, refund rate, average delivery time, on-time rate: no ratio metrics; the user (or agent) must divide two metrics, and AOV must be on USD non-cancelled only.
- Non-US value (EUR/GBP) and global value: not answerable; value by country shows US only.
- Total tips or tip rate: only USD card tips.
- Unique customers, repeat rate, customers per city: no metric (restricted field).
- Courier productivity, prep time, items per order, promo usage/discount cost: fields exist (prep_minutes also has -1 placeholders in 28 rows and 420 nulls) but no metrics.
- Per-restaurant or top restaurant questions: restaurant_id/name are fields but not dimensions.
- Day-of-week / hour-of-day: only one temporal dimension; fine if the compiler supports truncation.
- "Orders" or "sales" without qualifiers: order_count includes cancelled; "sales" has no metric.

## Names that can be misread

- order_count (includes cancelled), delivered_orders (excludes delivered-then-refunded), partial_refunds (a count, not money), refunded_orders (count of full refunds only; "refunds" total = refunded + partial), gross_value_usd ("gross" = incl. tax, tips, fees; refunded orders still counted), card_tips_usd (card only, USD only), delivery_minutes_total (sum, not an average).

## Count

Items rated WRONG: 0. Items rated DECISION: 3 (delivered_orders, gross_value_usd, courier_id classification). Total wrong or needs-a-decision: 3.
