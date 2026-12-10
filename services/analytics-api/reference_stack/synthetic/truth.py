"""Two independent answer keys (docs/design/SYNTHETIC_DATA_GENERATOR_SPEC.md section 7).

`ledger` reads the clean order table the generator built (one row per order, before any defect, amounts in integer cents) and applies the
named definitions. `recompute` reads only the Parquet the generator wrote and applies the same definitions with ordinary SQL and the cleaning
rules a certifier would have to choose (latest version per order, drop the test restaurant, USD only, and so on). The build fails if they
disagree. Neither uses the product.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import duckdb

from reference_stack.synthetic import reference as ref
from reference_stack.synthetic import star
from reference_stack.synthetic.config import GeneratorConfig
from reference_stack.synthetic.engine import connect, read_parquet

TEST_ID = ref.TEST_RESTAURANT[0]
_BASE = "regexp_replace(trim(lower(cuisine)), ' place$', '')"
CLEAN_CUISINE = f"(upper(substr({_BASE}, 1, 1)) || substr({_BASE}, 2))"  # every cuisine is one word

# name -> (unit, definition in words). The definitions are what a certified metric would have to say.
DEFINITIONS: dict[str, tuple[str, str]] = {
    "orders_distinct": ("count", "distinct orders, excluding the test restaurant"),
    "delivered_orders": ("count", "orders whose latest version has status delivered"),
    "cancelled_orders": ("count", "orders whose latest version has status cancelled"),
    "refunded_orders": ("count", "orders whose latest version has status refunded"),
    "partially_refunded_orders": ("count", "orders whose latest version has status partially_refunded"),
    "gross_value_usd_cents": ("cents", "sum of total_amount of each order's latest non-reversal version, USD only, excluding cancelled orders and test orders"),
    "refunds_usd_cents": ("cents", "minus the sum of total_amount over reversal rows, USD only"),
    "net_value_usd_cents": ("cents", "gross value minus refunds"),
    "tip_card_usd_cents": ("cents", "sum of tip_amount of the latest version, card payments only, USD, excluding cancelled orders (cash tips are not recorded)"),
    "reversal_rows": ("count", "rows with is_reversal true"),
    "naive_row_count": ("count", "count of every row, as a certification that ignored versions, reversals, duplicates and test orders would give"),
    "naive_sum_total_cents": ("cents", "sum of total_amount over every row and currency, as a naive certification would give"),
    "delivery_minutes_sum": ("minutes", "sum of delivery_minutes over each order's latest version, excluding null and the -1 placeholder"),
    "delivery_minutes_count": ("count", "number of orders counted in delivery_minutes_sum"),
    "day_boundary_orders": ("count", "orders whose UTC calendar day differs from their local calendar day"),
}
MAPS = {"orders_by_city": "distinct orders per city", "orders_by_month_local": "distinct orders per local month (YYYY-MM)",
        "orders_by_cuisine": "distinct orders per cleaned cuisine, excluding orphan restaurants"}
# Values the data itself can never show (the generator knows them, the output hides them). Ledger only.
HIDDEN = {"tip_true_all_methods_usd_cents": "tips really paid in USD on every payment method, including cash tips the data does not record"}


def ledger(con: duckdb.DuckDBPyConnection, cfg: GeneratorConfig) -> dict[str, Any]:
    """From the clean order table `ob` (built by `generate`). Amounts are integer cents."""
    d1 = cfg.on("D1")
    ft = "total" if d1 else "total - refund"  # what a row records as its total once the refund is in place or left to a reversal row
    one = lambda sql: int(con.execute(sql).fetchone()[0] or 0)  # noqa: E731
    live = "NOT is_test"
    values = {
        "orders_distinct": one(f"SELECT count(*) FROM ob WHERE {live}"),
        "delivered_orders": one(f"SELECT count(*) FROM ob WHERE {live} AND status = 'delivered'"),
        "cancelled_orders": one(f"SELECT count(*) FROM ob WHERE {live} AND status = 'cancelled'"),
        "refunded_orders": one(f"SELECT count(*) FROM ob WHERE {live} AND status = 'refunded'"),
        "partially_refunded_orders": one(f"SELECT count(*) FROM ob WHERE {live} AND status = 'partially_refunded'"),
        "gross_value_usd_cents": one(f"SELECT sum({ft}) FROM ob WHERE {live} AND status <> 'cancelled' AND currency = 'USD'"),
        "refunds_usd_cents": one(f"SELECT sum(refund) FROM ob WHERE {live} AND has_reversal AND currency = 'USD'"),
        "tip_card_usd_cents": one(f"SELECT sum(tip_rec) FROM ob WHERE {live} AND status <> 'cancelled' AND currency = 'USD' AND payment_method = 'card'"),
        "reversal_rows": one("SELECT count(*) FROM ob WHERE has_reversal"),
        "naive_row_count": one("SELECT count(*) + sum(CAST(is_late AS INT)) + sum(CAST(has_reversal AS INT)) + sum(CAST(is_dup AS INT)) FROM ob"),
        "naive_sum_total_cents": one(
            f"SELECT sum((CASE WHEN is_late THEN total ELSE {ft} END) + (CASE WHEN is_late THEN {ft} ELSE 0 END)"
            f" + (CASE WHEN has_reversal THEN -refund ELSE 0 END) + (CASE WHEN is_dup THEN {ft} ELSE 0 END)) FROM ob"),
        "delivery_minutes_sum": one(f"SELECT sum(delivery_true) FROM ob WHERE {live} AND delivery_true IS NOT NULL AND NOT delivery_sent"),
        "delivery_minutes_count": one(f"SELECT count(*) FROM ob WHERE {live} AND delivery_true IS NOT NULL AND NOT delivery_sent"),
        "day_boundary_orders": one(f"SELECT count(*) FROM ob WHERE {live} AND CAST(order_ts AS DATE) <> CAST(local_ts AS DATE)"),
    }
    values["net_value_usd_cents"] = values["gross_value_usd_cents"] - values["refunds_usd_cents"]
    maps = {
        "orders_by_city": dict(con.execute(f"SELECT city, count(*) FROM ob WHERE {live} GROUP BY 1 ORDER BY 1").fetchall()),
        "orders_by_month_local": dict(con.execute(f"SELECT strftime(local_ts, '%Y-%m'), count(*) FROM ob WHERE {live} GROUP BY 1 ORDER BY 1").fetchall()),
        "orders_by_cuisine": dict(con.execute(
            f"SELECT r.cuisine, count(*) FROM ob JOIN restaurants r ON r.restaurant_id = ob.true_restaurant_id WHERE {live} AND NOT ob.is_orphan GROUP BY 1 ORDER BY 1").fetchall()),
    }
    hidden = {"tip_true_all_methods_usd_cents": one(f"SELECT sum(tip_true) FROM ob WHERE {live} AND currency = 'USD'")}
    return {"values": values, "maps": {k: {a: int(b) for a, b in v.items()} for k, v in maps.items()}, "hidden": hidden}


def _scratch(parquet: Path) -> duckdb.DuckDBPyConnection:
    con = connect()
    con.execute("CREATE TABLE city_tz (city VARCHAR, tz VARCHAR)")
    con.executemany("INSERT INTO city_tz VALUES (?, ?)", [(c, tz) for c, _, tz, _ in ref.CITIES])
    con.execute(f"CREATE VIEW flat AS SELECT * FROM {read_parquet(parquet)}")
    return con


def recompute(out_dir: Path) -> dict[str, Any]:
    """From orders_flat.parquet only, with ordinary SQL and the cleaning rules written out."""
    con = _scratch(out_dir / "orders_flat.parquet")
    con.execute(f"""
        CREATE VIEW latest AS
        SELECT * EXCLUDE (rn) FROM (
            SELECT *, row_number() OVER (PARTITION BY order_id ORDER BY updated_at DESC, row_id DESC) AS rn
            FROM flat WHERE NOT is_reversal AND restaurant_id <> '{TEST_ID}'
        ) WHERE rn = 1
    """)
    cents = lambda expr: f"CAST(round(coalesce({expr}, 0) * 100) AS BIGINT)"  # noqa: E731
    one = lambda sql: int(con.execute(sql).fetchone()[0] or 0)  # noqa: E731
    local = "timezone(t.tz, l.order_ts AT TIME ZONE 'UTC')"
    values = {
        "orders_distinct": one("SELECT count(*) FROM latest"),
        "delivered_orders": one("SELECT count(*) FROM latest WHERE status = 'delivered'"),
        "cancelled_orders": one("SELECT count(*) FROM latest WHERE status = 'cancelled'"),
        "refunded_orders": one("SELECT count(*) FROM latest WHERE status = 'refunded'"),
        "partially_refunded_orders": one("SELECT count(*) FROM latest WHERE status = 'partially_refunded'"),
        "gross_value_usd_cents": one(f"SELECT {cents('sum(total_amount)')} FROM latest WHERE status <> 'cancelled' AND currency = 'USD'"),
        "refunds_usd_cents": one(f"SELECT -{cents('sum(total_amount)')} FROM flat WHERE is_reversal AND currency = 'USD' AND restaurant_id <> '{TEST_ID}'"),
        "tip_card_usd_cents": one(f"SELECT {cents('sum(tip_amount)')} FROM latest WHERE payment_method = 'card' AND status <> 'cancelled' AND currency = 'USD'"),
        "reversal_rows": one("SELECT count(*) FROM flat WHERE is_reversal"),
        "naive_row_count": one("SELECT count(*) FROM flat"),
        "naive_sum_total_cents": one(f"SELECT {cents('sum(total_amount)')} FROM flat"),
        "delivery_minutes_sum": one("SELECT sum(delivery_minutes) FROM latest WHERE delivery_minutes >= 0"),
        "delivery_minutes_count": one("SELECT count(*) FROM latest WHERE delivery_minutes >= 0"),
        "day_boundary_orders": one(f"SELECT count(*) FROM latest l JOIN city_tz t USING (city) WHERE CAST(l.order_ts AS DATE) <> CAST({local} AS DATE)"),
    }
    values["net_value_usd_cents"] = values["gross_value_usd_cents"] - values["refunds_usd_cents"]
    clean = CLEAN_CUISINE
    maps = {
        "orders_by_city": dict(con.execute("SELECT city, count(*) FROM latest GROUP BY 1 ORDER BY 1").fetchall()),
        "orders_by_month_local": dict(con.execute(f"SELECT strftime({local}, '%Y-%m'), count(*) FROM latest l JOIN city_tz t USING (city) GROUP BY 1 ORDER BY 1").fetchall()),
        "orders_by_cuisine": dict(con.execute(f"SELECT {clean}, count(*) FROM latest WHERE cuisine IS NOT NULL GROUP BY 1 ORDER BY 1").fetchall()),
    }
    return {"values": values, "maps": {k: {a: int(b) for a, b in v.items()} for k, v in maps.items()}}


def disagreements(truth: dict[str, Any], again: dict[str, Any]) -> list[str]:
    out = [f"{k}: ledger {truth['values'][k]} != recomputed {again['values'][k]}" for k in truth["values"] if truth["values"][k] != again["values"].get(k)]
    for name in truth["maps"]:
        if truth["maps"][name] != again["maps"].get(name):
            out.append(f"{name}: maps differ")
    return out


def observed_defects(out_dir: Path) -> dict[str, int]:
    """How many times each defect is visible in the output, from the Parquet alone. A defect switched off reads zero."""
    con = _scratch(out_dir / "orders_flat.parquet")
    one = lambda sql: int(con.execute(sql).fetchone()[0] or 0)  # noqa: E731
    clean = CLEAN_CUISINE
    return {
        "D1": one("SELECT count(*) FROM flat WHERE is_reversal"),
        "D2": one("SELECT count(*) FROM flat WHERE NOT is_reversal AND payment_method = 'cash' AND status <> 'cancelled' AND tip_amount = 0")
        if one("SELECT count(*) FROM flat WHERE payment_method = 'cash' AND tip_amount > 0") == 0 else 0,
        "D3": one("SELECT count(*) FROM (SELECT order_id FROM flat WHERE NOT is_reversal GROUP BY 1 HAVING count(DISTINCT updated_at) > 1)"),
        "D4": one("SELECT count(*) - count(DISTINCT (order_id, updated_at, is_reversal, status, total_amount)) FROM flat"),
        "D5": one("SELECT count(*) FROM flat f JOIN city_tz t USING (city) WHERE CAST(f.order_ts AS DATE) <> CAST(timezone(t.tz, f.order_ts AT TIME ZONE 'UTC') AS DATE)"),
        "D6": one("SELECT count(DISTINCT currency) - 1 FROM flat"),
        "D7": one("SELECT count(*) FROM flat WHERE delivery_minutes = -1 OR prep_minutes = -1"),
        "D8": one(f"SELECT count(DISTINCT cuisine) - count(DISTINCT {clean}) FROM flat WHERE cuisine IS NOT NULL"),
        "D9": one(f"SELECT count(*) FROM flat WHERE restaurant_id = '{TEST_ID}'"),
        "D10": one(f"SELECT count(*) FROM flat WHERE restaurant_name IS NULL AND restaurant_id <> '{TEST_ID}'"),
    }


# ---- the star schema (WP-D1): the same two-key method, written to truth_star.json so truth.json stays as it was ---------------------

STAR_DEFINITIONS: dict[str, tuple[str, str]] = {
    "star_orders": ("count", "real orders (one row each in star_orders)"),
    "star_order_lines": ("count", "order lines of real orders"),
    "items_sold": ("count", "sum of quantity over lines of orders that were not cancelled"),
    "item_quantity_all_orders": ("count", "sum of quantity over lines of every real order; divided by star_orders it is the average items per order"),
    "item_sales_usd_cents": ("cents", "quantity times unit price over lines of USD orders that were not cancelled"),
    "order_value_usd_cents": ("cents", "total_amount of USD orders that were not cancelled (equals gross_value_usd_cents)"),
    "fanout_order_value_usd_cents": ("cents", "the wrong number: order_value_usd_cents after joining orders to their lines, so each total counts once per line"),
    "payment_charges_usd_cents": ("cents", "sum of charge rows in star_payments, USD"),
    "payment_rows": ("count", "rows in star_payments"),
    "orders_without_payment": ("count", "real orders, not cancelled, with no charge row (planted)"),
    "orders_with_split_payment": ("count", "real orders with two charge rows (planted)"),
    "first_orders": ("count", "orders with order_number 1, which is the number of customers who ordered"),
    "reordered_lines": ("count", "lines whose item the customer had on an earlier order"),
    "order_placed_events": ("count", "rows in order_events, duplicates included"),
    "orders_placed_distinct": ("count", "order_placed events after removing duplicates: one per order and day"),
    "duplicate_events": ("count", "the extra events (planted)"),
    "shared_category_items_sold": ("count", "items_sold in the category that belongs to two cuisines"),
    "moved_restaurant_value_before_move_usd_cents": ("cents", "order_value_usd_cents of the moved restaurant before its move date"),
}
STAR_MAPS = {
    "items_sold_by_cuisine": "items_sold by the category's own cuisine (one route, adds up to items_sold)",
    "items_sold_by_cuisine_through_bridge": "the wrong number: items_sold by every cuisine the bridge lists, so the shared category counts twice",
    "item_sales_usd_cents_by_restaurant": "item_sales_usd_cents per restaurant, orphan orders left out",
    "payment_charges_usd_cents_by_restaurant": "payment_charges_usd_cents per restaurant, orphan orders left out",
    "order_value_usd_cents_by_city_as_of": "order_value_usd_cents by the restaurant's city on the order date, orphan orders left out",
    "order_value_usd_cents_by_city_current": "the same by the restaurant's city today",
    "orders_by_dow": "real orders by local day of week, 1 Monday",
}


def _ints(rows: list[tuple]) -> dict[str, int]:
    return {str(k): int(v) for k, v in rows}


def star_ledger(con: duckdb.DuckDBPyConnection, cfg: GeneratorConfig) -> dict[str, Any]:
    """From the generator's clean order table, its order lines and its record of which orders it tampered with. It does not read a `star_*` table,
    and it derives the cuisine from the restaurant and the dish name, not from the category tables."""
    ft = "ob.total" if cfg.on("D1") else "ob.total - ob.refund"
    one = lambda sql: int(con.execute(sql).fetchone()[0] or 0)  # noqa: E731
    rows = lambda sql: _ints(con.execute(sql).fetchall())  # noqa: E731
    lines = "ob JOIN order_items i ON i.order_id = ob.order_id"
    live, sold, usd = "NOT ob.is_test", "ob.status <> 'cancelled'", "ob.currency = 'USD'"
    value = f"{live} AND {sold} AND {usd}"
    first_cuisine, second_cuisine = star.SHARED_CUISINES
    shared = f"(r.cuisine IN ('{first_cuisine}', '{second_cuisine}') AND i.item_name LIKE '% {star.SHARED_DISH_TYPE}')"
    cooked = f"{lines} JOIN restaurants r ON r.restaurant_id = ob.true_restaurant_id"
    paid = f"{live} AND ob.status <> 'cancelled' AND ob.i NOT IN (SELECT i FROM trap_no_payment)"
    values = {
        "star_orders": one(f"SELECT count(*) FROM ob WHERE {live}"),
        "star_order_lines": one(f"SELECT count(*) FROM {lines} WHERE {live}"),
        "items_sold": one(f"SELECT sum(i.quantity) FROM {lines} WHERE {live} AND {sold}"),
        "item_quantity_all_orders": one(f"SELECT sum(i.quantity) FROM {lines} WHERE {live}"),
        "item_sales_usd_cents": one(f"SELECT sum(i.quantity * i.unit_price_cents) FROM {lines} WHERE {value}"),
        "order_value_usd_cents": one(f"SELECT sum({ft}) FROM ob WHERE {value}"),
        "fanout_order_value_usd_cents": one(f"SELECT sum(({ft}) * ob.items_count) FROM ob WHERE {value}"),
        "payment_charges_usd_cents": one(f"SELECT sum(ob.total) FROM ob WHERE {paid} AND {usd}"),
        "payment_rows": one(f"SELECT count(*) FROM ob WHERE {paid}") + one("SELECT count(*) FROM trap_split")
        + one(f"SELECT count(*) FROM ob WHERE {live} AND refund > 0"),
        "orders_without_payment": one("SELECT count(*) FROM trap_no_payment"),
        "orders_with_split_payment": one("SELECT count(*) FROM trap_split"),
        "first_orders": one(f"SELECT count(DISTINCT customer_id) FROM ob WHERE {live}"),
        "reordered_lines": one(
            f"SELECT count(*) FROM {lines} WHERE {live} AND EXISTS (SELECT 1 FROM ob p JOIN order_items j ON j.order_id = p.order_id "
            "WHERE p.customer_id = ob.customer_id AND j.item_id = i.item_id AND NOT p.is_test AND p.order_number < ob.order_number)"),
        "order_placed_events": one(f"SELECT count(*) FROM ob WHERE {live}") + one("SELECT count(*) FROM trap_duplicate_event"),
        "orders_placed_distinct": one(f"SELECT count(*) FROM ob WHERE {live}"),
        "duplicate_events": one("SELECT count(*) FROM trap_duplicate_event"),
        "shared_category_items_sold": one(f"SELECT sum(i.quantity) FROM {cooked} WHERE {live} AND {sold} AND {shared}"),
        "moved_restaurant_value_before_move_usd_cents": one(
            f"SELECT sum({ft}) FROM ob JOIN moved m ON m.restaurant_id = ob.true_restaurant_id WHERE {value} AND NOT ob.is_orphan AND CAST(ob.local_ts AS DATE) < m.moved_on"),
    }
    own = f"CASE WHEN {shared} THEN '{first_cuisine}' ELSE r.cuisine END"
    by_cuisine = rows(f"SELECT {own}, sum(i.quantity) FROM {cooked} WHERE {live} AND {sold} GROUP BY 1 ORDER BY 1")
    bridged = dict(by_cuisine)
    bridged[second_cuisine] = bridged.get(second_cuisine, 0) + values["shared_category_items_sold"]
    here = "ob.true_restaurant_id"
    placed = f"ob JOIN restaurants r ON r.restaurant_id = {here} JOIN cities c ON c.city_id = r.city_id LEFT JOIN moved m ON m.restaurant_id = {here}"
    maps = {
        "items_sold_by_cuisine": by_cuisine,
        "items_sold_by_cuisine_through_bridge": bridged,
        "item_sales_usd_cents_by_restaurant": rows(f"SELECT {here}, sum(i.quantity * i.unit_price_cents) FROM {lines} WHERE {value} AND NOT ob.is_orphan GROUP BY 1 ORDER BY 1"),
        "payment_charges_usd_cents_by_restaurant": rows(f"SELECT {here}, sum(ob.total) FROM ob WHERE {paid} AND {usd} AND NOT ob.is_orphan GROUP BY 1 ORDER BY 1"),
        "order_value_usd_cents_by_city_as_of": rows(
            f"SELECT CASE WHEN CAST(ob.local_ts AS DATE) < m.moved_on THEN m.old_city ELSE c.city END, sum({ft}) FROM {placed} WHERE {value} AND NOT ob.is_orphan GROUP BY 1 ORDER BY 1"),
        "order_value_usd_cents_by_city_current": rows(f"SELECT c.city, sum({ft}) FROM {placed} WHERE {value} AND NOT ob.is_orphan GROUP BY 1 ORDER BY 1"),
        "orders_by_dow": rows(f"SELECT isodow(local_ts), count(*) FROM ob WHERE {live} GROUP BY 1 ORDER BY 1"),
    }
    restaurant, old_city, new_city, moved_on = con.execute("SELECT restaurant_id, old_city, new_city, moved_on FROM moved").fetchone()
    return {"values": values, "maps": maps,
            "moved_restaurant": {"restaurant_id": restaurant, "old_city": old_city, "new_city": new_city, "moved_on": moved_on.isoformat()}}


def star_recompute(out_dir: Path) -> dict[str, Any]:
    """From the star-schema Parquet files only, joining them the way a correct query would."""
    con = connect()
    for name in star.STAR_TABLES:
        con.execute(f"CREATE VIEW {name} AS SELECT * FROM {read_parquet(out_dir / f'{name}.parquet')}")
    con.execute(f"CREATE VIEW restaurants AS SELECT * FROM {read_parquet(out_dir / 'restaurants.parquet')}")
    one = lambda sql: int(con.execute(sql).fetchone()[0] or 0)  # noqa: E731
    rows = lambda sql: _ints(con.execute(sql).fetchall())  # noqa: E731
    cents = lambda expr: f"CAST(round(coalesce({expr}, 0) * 100) AS BIGINT)"  # noqa: E731
    sold_lines = "star_order_items WHERE order_status <> 'cancelled'"
    value = "o.status <> 'cancelled' AND o.currency = 'USD'"
    charges = "star_payments p JOIN star_orders o USING (order_id) WHERE p.kind = 'charge'"
    shared = "(SELECT category_id FROM category_cuisines GROUP BY 1 HAVING count(*) > 1)"
    # the moved restaurant is the one with two history rows; its earlier row ends on the move date
    moved, moved_on = con.execute(
        "SELECT restaurant_id, min(valid_to) FROM restaurants_history GROUP BY 1 HAVING count(*) > 1").fetchone()
    values = {
        "star_orders": one("SELECT count(*) FROM star_orders"),
        "star_order_lines": one("SELECT count(*) FROM star_order_items"),
        "items_sold": one(f"SELECT sum(quantity) FROM {sold_lines}"),
        "item_quantity_all_orders": one("SELECT sum(quantity) FROM star_order_items"),
        "item_sales_usd_cents": one(f"SELECT {cents('sum(line_total)')} FROM {sold_lines} AND currency = 'USD'"),
        "order_value_usd_cents": one(f"SELECT {cents('sum(o.total_amount)')} FROM star_orders o WHERE {value}"),
        "fanout_order_value_usd_cents": one(f"SELECT {cents('sum(o.total_amount)')} FROM star_orders o JOIN star_order_items i USING (order_id) WHERE {value}"),
        "payment_charges_usd_cents": one(f"SELECT {cents('sum(p.amount)')} FROM {charges} AND p.currency = 'USD'"),
        "payment_rows": one("SELECT count(*) FROM star_payments"),
        "orders_without_payment": one(
            "SELECT count(*) FROM star_orders o WHERE o.status <> 'cancelled' AND NOT EXISTS (SELECT 1 FROM star_payments p WHERE p.order_id = o.order_id AND p.kind = 'charge')"),
        "orders_with_split_payment": one("SELECT count(*) FROM (SELECT order_id FROM star_payments WHERE kind = 'charge' GROUP BY 1 HAVING count(*) = 2)"),
        "first_orders": one("SELECT count(*) FROM star_orders WHERE order_number = 1"),
        "reordered_lines": one("SELECT count(*) FROM star_order_items WHERE reordered"),
        "order_placed_events": one("SELECT count(*) FROM order_events WHERE event_type = 'order_placed'"),
        "orders_placed_distinct": one("SELECT count(*) FROM (SELECT DISTINCT order_id, CAST(event_ts AS DATE) FROM order_events WHERE event_type = 'order_placed')"),
        "duplicate_events": one("SELECT count(*) - count(DISTINCT (order_id, event_type, CAST(event_ts AS DATE))) FROM order_events"),
        "shared_category_items_sold": one(
            f"SELECT sum(i.quantity) FROM star_order_items i JOIN menu_items m USING (item_id) WHERE i.order_status <> 'cancelled' AND m.category_id IN {shared}"),
        "moved_restaurant_value_before_move_usd_cents": one(
            f"SELECT {cents('sum(o.total_amount)')} FROM star_orders o WHERE {value} AND o.restaurant_id = '{moved}' AND o.order_date < DATE '{moved_on}'"),
    }
    menu = "star_order_items i JOIN menu_items m USING (item_id)"
    history = "star_orders o JOIN restaurants_history h ON h.restaurant_id = o.restaurant_id"
    maps = {
        "items_sold_by_cuisine": rows(
            f"SELECT k.cuisine, sum(i.quantity) FROM {menu} JOIN categories c USING (category_id) JOIN cuisines k ON k.cuisine_id = c.cuisine_id "
            "WHERE i.order_status <> 'cancelled' GROUP BY 1 ORDER BY 1"),
        "items_sold_by_cuisine_through_bridge": rows(
            f"SELECT k.cuisine, sum(i.quantity) FROM {menu} JOIN category_cuisines b USING (category_id) JOIN cuisines k ON k.cuisine_id = b.cuisine_id "
            "WHERE i.order_status <> 'cancelled' GROUP BY 1 ORDER BY 1"),
        "item_sales_usd_cents_by_restaurant": rows(
            f"SELECT o.restaurant_id, {cents('sum(i.line_total)')} FROM star_order_items i JOIN star_orders o USING (order_id) JOIN restaurants r ON r.restaurant_id = o.restaurant_id "
            f"WHERE {value} GROUP BY 1 ORDER BY 1"),
        "payment_charges_usd_cents_by_restaurant": rows(
            f"SELECT o.restaurant_id, {cents('sum(p.amount)')} FROM star_payments p JOIN star_orders o USING (order_id) JOIN restaurants r ON r.restaurant_id = o.restaurant_id "
            "WHERE p.kind = 'charge' AND p.currency = 'USD' GROUP BY 1 ORDER BY 1"),
        "order_value_usd_cents_by_city_as_of": rows(
            f"SELECT h.city, {cents('sum(o.total_amount)')} FROM {history} AND o.order_date >= h.valid_from AND o.order_date < h.valid_to WHERE {value} GROUP BY 1 ORDER BY 1"),
        "order_value_usd_cents_by_city_current": rows(
            f"SELECT h.city, {cents('sum(o.total_amount)')} FROM {history} AND h.valid_to = DATE '9999-12-31' WHERE {value} GROUP BY 1 ORDER BY 1"),
        "orders_by_dow": rows("SELECT order_dow, count(*) FROM star_orders GROUP BY 1 ORDER BY 1"),
    }
    cities = dict(con.execute(f"SELECT valid_to = DATE '9999-12-31', city FROM restaurants_history WHERE restaurant_id = '{moved}'").fetchall())
    return {"values": values, "maps": maps,
            "moved_restaurant": {"restaurant_id": moved, "old_city": cities[False], "new_city": cities[True], "moved_on": moved_on.isoformat()}}


__all__ = ["DEFINITIONS", "HIDDEN", "MAPS", "STAR_DEFINITIONS", "STAR_MAPS", "disagreements", "ledger", "observed_defects", "recompute",
           "star_ledger", "star_recompute"]
