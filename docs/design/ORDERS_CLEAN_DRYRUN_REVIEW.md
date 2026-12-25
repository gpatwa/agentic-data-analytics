# `orders_clean`: the dry-run review before it is created in Databricks (2026-11-28)

Status: **a review, nothing executed.** Creating the view in the warehouse needs your go-ahead after you read the statements below, and a working Databricks login (the `social-intelligence-free` profile showed `Valid: NO` when this was written). No table is changed: it is one `CREATE VIEW` on top of the certified `orders_current` view and the `restaurants` table.

Why it exists: the certified `cuisine` dimension read the order-level copy with planted spelling drift and gave counts 10 to 30 times too few (now withdrawn from all three certified contracts), and `order_ts` is UTC, so months were a few orders off. `orders_clean` takes cuisine and restaurant name from `restaurants` and adds `order_local_ts` in each city's time zone. `orders_current` and its certified meaning are untouched.

## What was checked offline (tier S on DuckDB, the same SQL logic)

| Check (from the domain expert's review) | Result |
|---|---|
| Rows and unique `order_id` after the join | **9,995 and 9,995**: the join neither multiplies nor drops orders (`restaurants` has 80 rows, 80 distinct ids) |
| Orders with no matching restaurant | **21** have no cuisine: these are the planted orphan restaurant references (defect D10), kept in the view with a null cuisine, as in the answer key (its cuisine counts exclude nulls) |
| Every city has a time zone | **0** orders without a local time |
| Daylight saving | **0 mismatches in 9,995** orders between the view's local time and Python's `zoneinfo`, including **1,775** orders in March and November. DuckDB's conversion is therefore right; the Databricks function `convert_timezone` is the part this review cannot test offline, so the live checks below decide it |
| Distinct cuisines | **12**, equal to the answer key; the month counts in local time equal the key's twelve months |

## The statements (printed by the loader; nothing was run)

```bash
cd services/analytics-api
PYTHONPATH=.:../.. python3 -m reference_stack.loaders synthetic --data <tier S dir> --engine databricks \
  --catalog dev --schema compass_synthetic_food_delivery --clean-view-only --dry-run
```

```text
DRY RUN (databricks): nothing was executed. Target dev.compass_synthetic_food_delivery

-- preflight (must return 0 tables):
SELECT COUNT(*) FROM `dev`.information_schema.tables WHERE table_schema = 'compass_synthetic_food_delivery' AND table_name = 'orders_clean';

-- step 1
CREATE VIEW `dev`.`compass_synthetic_food_delivery`.`orders_clean` COMMENT 'SYNTHETIC DATA: orders_current with the cuisine and restaurant name taken from restaurants (no spelling drift) and the order time in the local time of the city' AS SELECT c.`row_id`, c.`order_id`, c.`order_ts`, c.`city`, c.`country`, c.`restaurant_id`, c.`platform`, c.`status`, c.`subtotal`, c.`delivery_fee`, c.`service_fee`, c.`discount_amount`, c.`tax`, c.`tip_amount`, c.`total_amount`, c.`currency`, c.`payment_method`, c.`items_count`, c.`prep_minutes`, c.`delivery_minutes`, c.`courier_id`, c.`customer_id`, c.`customer_email`, c.`courier_phone`, c.`delivery_address`, c.`promo_code`, c.`is_reversal`, c.`updated_at`, r.`restaurant_name`, r.`cuisine`, convert_timezone('UTC', t.`tz`, c.`order_ts`) AS `order_local_ts` FROM `dev`.`compass_synthetic_food_delivery`.`orders_current` c LEFT JOIN `dev`.`compass_synthetic_food_delivery`.`restaurants` r ON c.`restaurant_id` = r.`restaurant_id` LEFT JOIN (VALUES ('New York', 'America/New_York'), ('Los Angeles', 'America/Los_Angeles'), ('Chicago', 'America/Chicago'), ('London', 'Europe/London'), ('Houston', 'America/Chicago'), ('Phoenix', 'America/Phoenix'), ('Philadelphia', 'America/New_York'), ('San Antonio', 'America/Chicago'), ('San Diego', 'America/Los_Angeles'), ('Dallas', 'America/Chicago'), ('Berlin', 'Europe/Berlin'), ('Paris', 'Europe/Paris'), ('San Jose', 'America/Los_Angeles'), ('Austin', 'America/Chicago'), ('Jacksonville', 'America/New_York'), ('Manchester', 'Europe/London'), ('Madrid', 'Europe/Madrid'), ('Seattle', 'America/Los_Angeles'), ('Denver', 'America/Denver'), ('Boston', 'America/New_York'), ('Rome', 'Europe/Rome'), ('Nashville', 'America/Chicago'), ('Portland', 'America/Los_Angeles'), ('Munich', 'Europe/Berlin'), ('Las Vegas', 'America/Los_Angeles'), ('Atlanta', 'America/New_York'), ('Birmingham', 'Europe/London'), ('Miami', 'America/New_York'), ('Lyon', 'Europe/Paris'), ('Barcelona', 'Europe/Madrid'), ('Minneapolis', 'America/Chicago'), ('Hamburg', 'Europe/Berlin'), ('Milan', 'Europe/Rome'), ('Tampa', 'America/New_York'), ('Leeds', 'Europe/London'), ('Cologne', 'Europe/Berlin'), ('Marseille', 'Europe/Paris'), ('Salt Lake City', 'America/Denver'), ('Glasgow', 'Europe/London'), ('Valencia', 'Europe/Madrid')) AS t(`city`, `tz`) ON c.`city` = t.`city`;

-- checks after loading:
-- rows:orders_clean: expect 9995
SELECT COUNT(*) FROM `dev`.`compass_synthetic_food_delivery`.`orders_clean`;
-- key_unique:orders_clean: expect 0
SELECT COUNT(*) - COUNT(DISTINCT order_id) FROM `dev`.`compass_synthetic_food_delivery`.`orders_clean`;
-- orders_clean:orders_by_cuisine: expect 12 entries
SELECT cuisine, COUNT(*) FROM `dev`.`compass_synthetic_food_delivery`.`orders_clean` WHERE cuisine IS NOT NULL GROUP BY 1;
-- orders_clean:orders_by_month_local: expect 12 entries
SELECT date_format(order_local_ts, 'yyyy-MM'), COUNT(*) FROM `dev`.`compass_synthetic_food_delivery`.`orders_clean` GROUP BY 1;

-- cleanup, only on the owner's request, and only for the schema this run created:
DROP VIEW `dev`.`compass_synthetic_food_delivery`.`orders_clean`;

-- note: Clean-view-only: needs orders_current and restaurants to exist. The cuisine is the restaurant's own value, so no spelling is guessed.
-- note: The time zone of each city is written into the view from the generator's reference list.
-- note: SYNTHETIC DATA: generated, not real, not customer data.
```

## What the live run checks (it stops on any mismatch)

Four SELECTs against the answer key after the `CREATE VIEW`: 9,995 rows, no duplicate `order_id`, the twelve cuisines with the key's counts, and the twelve months in local time with the key's counts. The month check is the one that tests Databricks' time-zone handling at the daylight-saving boundaries. Cleanup is one `DROP VIEW` on `orders_clean` only, and only if you ask.

## If you approve

Say go (with the same host, catalog, schema, warehouse and 15-minute cap as the G5 approval). I record an approval that names `orders_clean`, you refresh the login, and the loader runs `--clean-view-only --execute` (five statements). Before anything is certified over the view, the 30 builder questions are rerun on Databricks.

## Not covered by the view, by design

`restaurants` is read as a plain lookup. If a restaurant's cuisine changed over time you would need an as-of join; in this synthetic data it does not change, and a customer's data needs that question asked first. Reversal rows stay out, so refunds and net value are still refused.
