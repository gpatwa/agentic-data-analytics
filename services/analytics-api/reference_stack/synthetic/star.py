"""The star-schema extension (WP-D1): a menu hierarchy, a calendar, restaurant history and clean fact tables with planted traps. SYNTHETIC DATA.

Nothing here changes a row or a column that existed before. New columns are appended to `orders` and `order_items`; everything else is a new
table, listed in the manifest under `star_tables`, apart from the seven original tables.

Why there are `star_*` tables: `orders` holds several rows per order (late versions, reversals, duplicates, test orders), so nothing can join to
it many-to-one. `star_orders` is one row per real order, `star_order_items` its lines, and `star_payments` its payment rows. The payment traps
are planted in `star_payments`, so `payments` stays as it was.

The planted traps (counts in `config.StarTraps`):
- some delivered orders have no payment row;
- some charges are split into two rows that add up to the order total;
- one restaurant moved city on a known date (`restaurants_history`, valid_to exclusive);
- one category, "Noodles", belongs to two cuisines through the bridge `category_cuisines`, so summing through the bridge counts it twice;
- some orders have a second `order_placed` event on the same day.

Meaning of the new columns:
- `order_number`: 1 for a customer's first order, counting every real order (cancelled ones too) by `order_ts`. Null for test orders.
- `days_since_prior_order`: UTC calendar days since the customer's previous order. Null for the first.
- `order_dow` (1 Monday to 7 Sunday) and `order_hour`: in the ordering city's local time, like `calendar.dow`.
- `reordered`: the customer had this `item_id` on an earlier order. `add_to_cart_order`: 1 to the number of lines, in the order they were added.
- `item_id`: the line's dish on the menu of the restaurant that cooked it (for an orphan or test order, the restaurant the record lost).
"""

from __future__ import annotations

from datetime import date, timedelta

import duckdb

from reference_stack.synthetic import reference as ref
from reference_stack.synthetic.config import STAR_TRAPS, GeneratorConfig
from reference_stack.synthetic.engine import money, u

STAR_TABLES = ("cuisines", "categories", "category_cuisines", "menu_items", "calendar", "restaurants_history",
               "star_orders", "star_order_items", "star_payments", "order_events")
STAR_ORDER_BY = {"cuisines": "cuisine_id", "categories": "category_id", "category_cuisines": "category_id, cuisine_id", "menu_items": "item_id",
                 "calendar": "d", "restaurants_history": "restaurant_id, valid_from", "star_orders": "order_id",
                 "star_order_items": "order_id, line_no", "star_payments": "payment_id", "order_events": "event_id"}
SHARED_CATEGORY = "Noodles"
SHARED_CUISINES = ("Thai", "Chinese")  # the first is the category's own cuisine; the second is the extra route through the bridge
SHARED_DISH_TYPE = "Bowl"
DISH_TYPES = ("Plate", "Bowl", "Wrap")  # the last word of every dish name
ALWAYS = (date(2000, 1, 1), date(9999, 12, 31))
OLD_CITIES = ("Boston", "Chicago")  # where the moved restaurant was before: the first of these it is not in now (both USD)


def move_date(cfg: GeneratorConfig) -> date:
    return date.fromisoformat(cfg.start_date) + timedelta(days=cfg.days // 2)


def add_order_sequence(con: duckdb.DuckDBPyConnection) -> None:
    """Per-order columns on the clean table, before any row is emitted, so every version of an order carries the same values."""
    con.execute("""
        CREATE TABLE ob_seq AS
        WITH seq AS (
            SELECT i, CAST(row_number() OVER w AS INTEGER) AS order_number,
                   CAST(date_diff('day', lag(CAST(order_ts AS DATE)) OVER w, CAST(order_ts AS DATE)) AS INTEGER) AS days_since_prior_order
            FROM ob WHERE NOT is_test
            WINDOW w AS (PARTITION BY customer_id ORDER BY order_ts, order_id)
        )
        SELECT ob.*, seq.order_number, seq.days_since_prior_order,
               CAST(isodow(ob.local_ts) AS INTEGER) AS order_dow, CAST(hour(ob.local_ts) AS INTEGER) AS order_hour
        FROM ob LEFT JOIN seq ON seq.i = ob.i
    """)  # a new table, not an UPDATE: rewriting the wide order table in place is several times slower at tier M
    con.execute("DROP TABLE ob")
    con.execute("ALTER TABLE ob_seq RENAME TO ob")


def _menu(con: duckdb.DuckDBPyConnection, cfg: GeneratorConfig) -> None:
    con.execute("CREATE TABLE cuisines (cuisine_id INTEGER, cuisine VARCHAR)")
    con.executemany("INSERT INTO cuisines VALUES (?, ?)", [(n, c) for n, c in enumerate(ref.CUISINES, 1)])
    ids = {c: n for n, c in enumerate(ref.CUISINES, 1)}
    categories: list[tuple[int, str, int]] = []
    routes: list[tuple[str, str, int]] = []  # (restaurant cuisine, dish type, category_id)
    shared_id = None
    for cuisine in ref.CUISINES:
        for kind in DISH_TYPES:
            if kind == SHARED_DISH_TYPE and cuisine in SHARED_CUISINES:
                if shared_id is None:
                    shared_id = len(categories) + 1
                    categories.append((shared_id, SHARED_CATEGORY, ids[SHARED_CUISINES[0]]))
                routes.append((cuisine, kind, shared_id))
                continue
            categories.append((len(categories) + 1, f"{cuisine} {kind}s", ids[cuisine]))
            routes.append((cuisine, kind, len(categories)))
    con.execute("CREATE TABLE categories (category_id INTEGER, category VARCHAR, cuisine_id INTEGER)")
    con.executemany("INSERT INTO categories VALUES (?, ?, ?)", categories)
    con.execute("CREATE TABLE category_cuisines (category_id INTEGER, cuisine_id INTEGER)")
    con.executemany("INSERT INTO category_cuisines VALUES (?, ?)", [(c, k) for c, _, k in categories] + [(shared_id, ids[SHARED_CUISINES[1]])])
    con.execute("CREATE TABLE routes (cuisine VARCHAR, dish_type VARCHAR, category_id INTEGER)")
    con.executemany("INSERT INTO routes VALUES (?, ?, ?)", routes)
    con.execute("CREATE TABLE dishes (dish_no INTEGER, name VARCHAR)")
    con.executemany("INSERT INTO dishes VALUES (?, ?)", list(enumerate(ref.DISHES, 1)))
    con.execute(f"""
        CREATE TABLE menu_items AS
        SELECT 'I' || substr(r.restaurant_id, 2) || '-' || lpad(CAST(d.dish_no AS VARCHAR), 2, '0') AS item_id, r.restaurant_id, t.category_id, d.name,
               CAST(300 + floor({u(cfg.seed, 'list_price', f'r.rn * {len(ref.DISHES)} + d.dish_no')} * 2500) AS INTEGER) AS list_price_cents
        FROM restaurants r CROSS JOIN dishes d
        JOIN routes t ON t.cuisine = r.cuisine AND t.dish_type = split_part(d.name, ' ', 2)
    """)


def _extend_order_items(con: duckdb.DuckDBPyConnection, cfg: GeneratorConfig) -> None:
    cart = u(cfg.seed, "cart", "ob.i * 8 + oi.line_no")
    con.execute(f"""
        CREATE TABLE order_items_x AS
        WITH lines AS (
            SELECT oi.*, m.item_id, ob.customer_id, ob.order_number,
                   CAST(row_number() OVER (PARTITION BY oi.order_id ORDER BY {cart}, oi.line_no) AS INTEGER) AS add_to_cart_order
            FROM order_items oi
            JOIN ob ON ob.order_id = oi.order_id
            JOIN menu_items m ON m.restaurant_id = ob.true_restaurant_id AND m.name = oi.item_name
        ), firsts AS (
            SELECT customer_id, item_id, min(order_number) AS first_number FROM lines WHERE order_number IS NOT NULL GROUP BY 1, 2
        )
        SELECT l.order_id, l.line_no, l.item_name, l.quantity, l.unit_price_cents, l.item_id, l.add_to_cart_order,
               coalesce(l.order_number > f.first_number, false) AS reordered
        FROM lines l LEFT JOIN firsts f ON f.customer_id = l.customer_id AND f.item_id = l.item_id
    """)
    con.execute("DROP TABLE order_items")
    con.execute("ALTER TABLE order_items_x RENAME TO order_items")


def _calendar(con: duckdb.DuckDBPyConnection, cfg: GeneratorConfig) -> None:
    start = date.fromisoformat(cfg.start_date)
    first, last = start - timedelta(days=1), start + timedelta(days=cfg.days)  # a UTC day can fall one day outside the local range
    con.execute(f"""
        CREATE TABLE calendar AS
        SELECT CAST(t.x AS DATE) AS d, CAST(isodow(t.x) AS INTEGER) AS dow, CAST(date_trunc('week', t.x) AS DATE) AS week_start, strftime(t.x, '%Y-%m') AS month
        FROM generate_series(DATE '{first}', DATE '{last}', INTERVAL 1 DAY) t(x)
    """)


def _history(con: duckdb.DuckDBPyConnection, cfg: GeneratorConfig) -> None:
    """One open-ended row per restaurant, except the busiest USD restaurant, which has two: the old city up to the move date, today's city from it.

    The order records are left alone: `orders.city` shows today's city for the whole year. Only the history knows about the move."""
    con.execute("""
        CREATE TABLE moved AS
        SELECT r.restaurant_id, c.city AS new_city
        FROM restaurants r JOIN cities c USING (city_id) JOIN ob ON ob.true_restaurant_id = r.restaurant_id
        WHERE c.currency = 'USD' AND NOT ob.is_test AND NOT ob.is_orphan
        GROUP BY 1, 2 ORDER BY count(*) DESC, 1 LIMIT 1
    """)
    new_city = con.execute("SELECT new_city FROM moved").fetchone()[0]
    old_city = next(c for c in OLD_CITIES if c != new_city)
    moved_on, (always, forever) = move_date(cfg), ALWAYS
    con.execute(f"ALTER TABLE moved ADD COLUMN old_city VARCHAR DEFAULT '{old_city}'")
    con.execute(f"ALTER TABLE moved ADD COLUMN moved_on DATE DEFAULT DATE '{moved_on}'")
    con.execute(f"""
        CREATE TABLE restaurants_history AS
        SELECT r.restaurant_id, r.city_id, c.city,
               CASE WHEN m.restaurant_id IS NULL THEN DATE '{always}' ELSE m.moved_on END AS valid_from, DATE '{forever}' AS valid_to
        FROM restaurants r JOIN cities c USING (city_id) LEFT JOIN moved m USING (restaurant_id)
        UNION ALL
        SELECT m.restaurant_id, c.city_id, c.city, DATE '{always}', m.moved_on FROM moved m JOIN cities c ON c.city = m.old_city
    """)


def _facts(con: duckdb.DuckDBPyConnection, cfg: GeneratorConfig) -> None:
    s, traps = cfg.seed, STAR_TRAPS
    # one row per real order: the latest recorded version of the emitted rows, no reversal rows, no test restaurant
    con.execute(f"""
        CREATE TABLE star_orders AS
        WITH latest AS (
            SELECT *, row_number() OVER (PARTITION BY order_id ORDER BY updated_at DESC, row_id DESC) AS rn
            FROM orders WHERE NOT is_reversal AND restaurant_id <> '{ref.TEST_RESTAURANT[0]}'
        )
        SELECT l.order_id, l.order_ts, CAST(ob.local_ts AS DATE) AS order_date, l.city, l.country, l.restaurant_id, l.courier_id, l.customer_id,
               l.platform, l.status, l.payment_method, l.currency, l.subtotal, l.total_amount, l.items_count,
               l.order_number, l.days_since_prior_order, l.order_dow, l.order_hour
        FROM latest l JOIN ob ON ob.order_id = l.order_id WHERE l.rn = 1
    """)
    con.execute(f"""
        CREATE TABLE star_order_items AS
        SELECT i.order_id, i.line_no, i.item_id, i.quantity, i.unit_price_cents, {money('i.quantity * i.unit_price_cents')} AS line_total,
               o.currency, o.status AS order_status, i.add_to_cart_order, i.reordered
        FROM order_items i JOIN star_orders o ON o.order_id = i.order_id
    """)
    # the affected orders are picked by a keyed hash, so the same seed always picks the same ones
    con.execute(f"""
        CREATE TABLE trap_no_payment AS
        SELECT i, order_id FROM ob WHERE NOT is_test AND status = 'delivered' ORDER BY {u(s, 'nopay', 'i')}, i LIMIT {traps.orders_without_payment}
    """)
    con.execute(f"""
        CREATE TABLE trap_split AS
        SELECT i, order_id FROM ob WHERE NOT is_test AND status = 'delivered' AND total >= 2 AND i NOT IN (SELECT i FROM trap_no_payment)
        ORDER BY {u(s, 'split', 'i')}, i LIMIT {traps.split_payments}
    """)
    first_part = money("CAST(round(p.amount * 100) AS BIGINT) * 3 // 5")
    con.execute(f"""
        CREATE TABLE star_payments AS
        WITH p AS (SELECT * FROM payments WHERE order_id IN (SELECT order_id FROM star_orders)
                   AND NOT (kind = 'charge' AND order_id IN (SELECT order_id FROM trap_no_payment))),
        split AS (SELECT * FROM p WHERE kind = 'charge' AND order_id IN (SELECT order_id FROM trap_split))
        SELECT * FROM p WHERE NOT (kind = 'charge' AND order_id IN (SELECT order_id FROM trap_split))
        UNION ALL
        SELECT p.payment_id || '1', p.order_id, p.event_ts, p.kind, {first_part}, p.currency, p.payment_method FROM split p
        UNION ALL
        SELECT p.payment_id || '2', p.order_id, p.event_ts, p.kind, CAST(p.amount - {first_part} AS DECIMAL(12,2)), p.currency, p.payment_method FROM split p
    """)
    # duplicates sit five minutes after the first event; the minute limit keeps both on the same UTC and local day
    con.execute(f"""
        CREATE TABLE trap_duplicate_event AS
        SELECT i, order_id FROM ob WHERE NOT is_test AND minute(order_ts) < 50 AND minute(local_ts) < 50
        ORDER BY {u(s, 'dupevent', 'i')}, i LIMIT {traps.duplicate_events}
    """)
    con.execute("""
        CREATE TABLE order_events AS
        SELECT 'E' || substr(order_id, 2) || '-1' AS event_id, order_id, 'order_placed' AS event_type, order_ts AS event_ts FROM ob WHERE NOT is_test
        UNION ALL
        SELECT 'E' || substr(ob.order_id, 2) || '-2', ob.order_id, 'order_placed', ob.order_ts + INTERVAL 5 MINUTE
        FROM ob JOIN trap_duplicate_event t ON t.i = ob.i
    """)


def build(con: duckdb.DuckDBPyConnection, cfg: GeneratorConfig) -> None:
    """After the original tables are emitted."""
    _menu(con, cfg)
    _extend_order_items(con, cfg)
    _calendar(con, cfg)
    _history(con, cfg)
    _facts(con, cfg)


__all__ = ["SHARED_CATEGORY", "SHARED_CUISINES", "STAR_ORDER_BY", "STAR_TABLES", "add_order_sequence", "build", "move_date"]
