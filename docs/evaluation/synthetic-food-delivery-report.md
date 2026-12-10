# Synthetic food-delivery data: generator report

SYNTHETIC DATA. Generated, not real, not customer data and not data from any named company. Regenerate this page with `python -m reference_stack.synthetic.report`.

- Generator `fd-1.1.0`, tier `S` (10,000 orders), seed `20260101`, start 2025-01-01, 365 days
- Config digest `67f556b999fe7923`, logical digest `9c0f4ba49c6d974e`
- The rates are plausible guesses by the authors, not measured from any real platform.

## Tables

| Table | Rows |
|---|---|
| `restaurants` | 80 |
| `couriers` | 60 |
| `customers` | 2,000 |
| `orders` | 11,126 |
| `order_items` | 25,975 |
| `payments` | 9,813 |
| `orders_flat` | 11,126 |

## Defects, by how well their real analogue is evidenced

| ID | Evidence | Defect | Rate parameter | Visible in the output |
|---|---|---|---|---|
| D1 | reviewed | cancellations and refunds are separate reversal rows with negative amounts | structural | 404 |
| D2 | reviewed | cash tips are not recorded in the tip field | structural | 988 |
| D3 | partly reviewed | late-arriving versions: an order is re-recorded with a corrected status | 0.7 | 681 |
| D7 | partly reviewed | nulls and placeholder values (-1) in minutes columns | 0.005 | 80 |
| D8 | partly reviewed | cuisine spelling drift | 0.15 | 48 |
| D4 | general | duplicate events: an identical row written twice | 0.003 | 41 |
| D5 | general | order_ts is stored in UTC while the business day is local | structural | 3,133 |
| D6 | general | mixed currencies in one amount column | structural | 2 |
| D9 | general | test orders at a test restaurant with 0.01 amounts | 0.0005 | 5 |
| D10 | general | orphan restaurant references | 0.002 | 23 |

## Two answer keys

The generator's ledger (from the clean order table, in integer cents) and a DuckDB recomputation from the Parquet alone: **0 disagreement(s)** over 15 values and 3 breakdowns.

| Definition | Unit | Value | What it says |
|---|---|---|---|
| `cancelled_orders` | count | 591 | orders whose latest version has status cancelled |
| `day_boundary_orders` | count | 2,810 | orders whose UTC calendar day differs from their local calendar day |
| `delivered_orders` | count | 9,000 | orders whose latest version has status delivered |
| `delivery_minutes_count` | count | 9,359 | number of orders counted in delivery_minutes_sum |
| `delivery_minutes_sum` | minutes | 221,108 | sum of delivery_minutes over each order's latest version, excluding null and the -1 placeholder |
| `gross_value_usd_cents` | cents | 54,501,203 | sum of total_amount of each order's latest non-reversal version, USD only, excluding cancelled orders and test orders |
| `naive_row_count` | count | 11,126 | count of every row, as a certification that ignored versions, reversals, duplicates and test orders would give |
| `naive_sum_total_cents` | cents | 79,865,099 | sum of total_amount over every row and currency, as a naive certification would give |
| `net_value_usd_cents` | cents | 52,772,308 | gross value minus refunds |
| `orders_distinct` | count | 9,995 | distinct orders, excluding the test restaurant |
| `partially_refunded_orders` | count | 160 | orders whose latest version has status partially_refunded |
| `refunded_orders` | count | 244 | orders whose latest version has status refunded |
| `refunds_usd_cents` | cents | 1,728,895 | minus the sum of total_amount over reversal rows, USD only |
| `reversal_rows` | count | 404 | rows with is_reversal true |
| `tip_card_usd_cents` | cents | 2,471,749 | sum of tip_amount of the latest version, card payments only, USD, excluding cancelled orders (cash tips are not recorded) |

Hidden from the data by D2: tips really paid in USD on every payment method come to 3,864,099 cents, against 2,471,749 cents recorded on card orders alone.

Neither key uses the product. A certified definition must choose among these (for example whether revenue includes reversals); the naive values show what an unexamined certification would report.

## Star schema

New tables for multi-table questions, listed apart from the seven above (digest `1c2fca28cae3fe6c`).

| Table | Rows |
|---|---|
| `cuisines` | 12 |
| `categories` | 35 |
| `category_cuisines` | 36 |
| `menu_items` | 2,400 |
| `calendar` | 367 |
| `restaurants_history` | 81 |
| `star_orders` | 9,995 |
| `star_order_items` | 25,963 |
| `star_payments` | 9,812 |
| `order_events` | 10,008 |

### Planted traps

| Trap | Known answer |
|---|---|
| Delivered orders with no payment row | 7 orders |
| Charges split into two rows | 11 orders |
| Restaurant that moved city | `R000001`, Boston to New York on 2025-07-02; 2,838,231 cents of order value before the move |
| Category listed under two cuisines | 2,420 items sold would count twice through the bridge |
| Duplicate events on one day | 13 extra events |

### Star answer keys

Ledger and recomputation from the star Parquet: **0 disagreement(s)** over 18 values and 7 breakdowns.

| Definition | Unit | Value | What it says |
|---|---|---|---|
| `duplicate_events` | count | 13 | the extra events (planted) |
| `fanout_order_value_usd_cents` | cents | 200,212,119 | the wrong number: order_value_usd_cents after joining orders to their lines, so each total counts once per line |
| `first_orders` | count | 1,965 | orders with order_number 1, which is the number of customers who ordered |
| `item_quantity_all_orders` | count | 37,218 | sum of quantity over lines of every real order; divided by star_orders it is the average items per order |
| `item_sales_usd_cents` | cents | 40,966,078 | quantity times unit price over lines of USD orders that were not cancelled |
| `items_sold` | count | 34,945 | sum of quantity over lines of orders that were not cancelled |
| `moved_restaurant_value_before_move_usd_cents` | cents | 2,838,231 | order_value_usd_cents of the moved restaurant before its move date |
| `order_placed_events` | count | 10,008 | rows in order_events, duplicates included |
| `order_value_usd_cents` | cents | 54,501,203 | total_amount of USD orders that were not cancelled (equals gross_value_usd_cents) |
| `orders_placed_distinct` | count | 9,995 | order_placed events after removing duplicates: one per order and day |
| `orders_with_split_payment` | count | 11 | real orders with two charge rows (planted) |
| `orders_without_payment` | count | 7 | real orders, not cancelled, with no charge row (planted) |
| `payment_charges_usd_cents` | cents | 54,477,410 | sum of charge rows in star_payments, USD |
| `payment_rows` | count | 9,812 | rows in star_payments |
| `reordered_lines` | count | 172 | lines whose item the customer had on an earlier order |
| `shared_category_items_sold` | count | 2,420 | items_sold in the category that belongs to two cuisines |
| `star_order_lines` | count | 25,963 | order lines of real orders |
| `star_orders` | count | 9,995 | real orders (one row each in star_orders) |
