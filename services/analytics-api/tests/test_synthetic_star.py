"""WP-D1: the synthetic star schema. Every planted trap is present with its known count, the two answer keys agree, the earlier tables are
unchanged, and the draft contract matches the data and stays a draft. The checks here are computed in plain Python from the Parquet rows."""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal

import duckdb
import pytest
from reference_stack import synthetic_star_contract as star_contract
from reference_stack.synthetic import truth as T
from reference_stack.synthetic.config import DEFECTS, STAR_TRAPS, GeneratorConfig
from reference_stack.synthetic.engine import logical_digest, table_digest
from reference_stack.synthetic.food_delivery import TABLES, generate
from reference_stack.synthetic.star import SHARED_CATEGORY, STAR_TABLES

from app.compiler.join_validation import _safe_reachable_datasets

NEW_COLUMNS = {"orders": ["order_number", "days_since_prior_order", "order_dow", "order_hour"],
               "order_items": ["item_id", "add_to_cart_order", "reordered"]}


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    out = tmp_path_factory.mktemp("star")
    return out, generate(GeneratorConfig(tier="S"), out).body


@pytest.fixture(scope="module")
def data(run):
    """Every table as a list of dicts."""
    out, _ = run
    con = duckdb.connect()

    def rows(name):
        cursor = con.execute(f"SELECT * FROM '{out / (name + '.parquet')}'")
        names = [c[0] for c in cursor.description]
        return [dict(zip(names, r)) for r in cursor.fetchall()]

    return {name: rows(name) for name in (*STAR_TABLES, "orders", "order_items", "payments", "restaurants")}


@pytest.fixture(scope="module")
def truth(run):
    return json.loads((run[0] / "truth_star.json").read_text())


def cents(amount: Decimal) -> int:
    return int(amount * 100)


def usd_sold(order):
    return order["status"] != "cancelled" and order["currency"] == "USD"


# ---- the earlier data is unchanged ------------------------------------------------------------------------------------------------


def test_the_seven_original_tables_without_the_new_columns_are_exactly_what_the_previous_generator_wrote(run):
    """`33b366fc5ce0dffa` is the logical digest generator fd-1.0.0 pinned for tier S before the star schema."""
    out, manifest = run
    con = duckdb.connect()
    digests = {}
    for name in TABLES:
        columns, added = manifest["tables"][name]["columns"], NEW_COLUMNS.get(name, [])
        assert columns[len(columns) - len(added):] == added  # appended at the end
        old = ", ".join(f'"{c}"' for c in columns if c not in added)
        digests[name] = table_digest(con, f"(SELECT {old} FROM '{out / (name + '.parquet')}')")
    assert logical_digest(digests).startswith("33b366fc5ce0dffa")


def test_the_star_tables_are_listed_apart_so_the_loaders_and_grants_still_see_seven(run):
    _, manifest = run
    assert set(manifest["tables"]) == set(TABLES) and len(TABLES) == 7 and not set(TABLES) & set(STAR_TABLES)
    assert set(manifest["star_tables"]) == set(STAR_TABLES) == set(manifest["star_table_comments"])
    assert all(c.startswith("SYNTHETIC DATA") for c in manifest["star_table_comments"].values())


def test_the_star_tables_are_deterministic(tmp_path_factory, run):
    again = generate(GeneratorConfig(tier="S"), tmp_path_factory.mktemp("star_again")).body
    assert again["star_logical_digest"] == run[1]["star_logical_digest"]
    other = generate(GeneratorConfig(tier="S", seed=7), tmp_path_factory.mktemp("star_seed")).body
    assert other["star_logical_digest"] != run[1]["star_logical_digest"]


# ---- the two answer keys ------------------------------------------------------------------------------------------------------------


def test_the_star_ledger_and_the_recomputation_agree(run, truth):
    again = T.star_recompute(run[0])
    assert T.disagreements(truth, again) == [] and truth["moved_restaurant"] == again["moved_restaurant"]
    assert set(truth["values"]) == set(T.STAR_DEFINITIONS) and set(truth["maps"]) == set(T.STAR_MAPS)


@pytest.mark.parametrize("off", [("D1",), ("D3",), ("D4",), ("D6",), ("D9",), ("D10",), tuple(d for d in DEFECTS if d != "D5")])
def test_the_star_keys_agree_with_defects_off_and_the_traps_stay(tmp_path_factory, off):
    out = tmp_path_factory.mktemp("star_off")
    generate(GeneratorConfig(tier="T", defects=tuple(d for d in DEFECTS if d not in off)), out)
    truth = json.loads((out / "truth_star.json").read_text())
    assert T.disagreements(truth, T.star_recompute(out)) == []
    v = truth["values"]
    assert (v["orders_without_payment"], v["orders_with_split_payment"], v["duplicate_events"]) == (7, 11, 13)


def test_order_value_is_the_original_gross_value(run, truth):
    original = json.loads((run[0] / "truth.json").read_text())["values"]
    assert truth["values"]["order_value_usd_cents"] == original["gross_value_usd_cents"]
    assert truth["values"]["star_orders"] == original["orders_distinct"]


def test_the_main_totals_match_a_plain_python_sum(data, truth):
    v = truth["values"]
    orders = {o["order_id"]: o for o in data["star_orders"]}
    assert len(orders) == len(data["star_orders"]) == v["star_orders"]
    lines = data["star_order_items"]
    assert sum(i["quantity"] for i in lines if orders[i["order_id"]]["status"] != "cancelled") == v["items_sold"]
    assert sum(i["quantity"] * i["unit_price_cents"] for i in lines if usd_sold(orders[i["order_id"]])) == v["item_sales_usd_cents"]
    assert sum(cents(o["total_amount"]) for o in orders.values() if usd_sold(o)) == v["order_value_usd_cents"]
    per_order = Counter(i["order_id"] for i in lines)
    assert sum(cents(o["total_amount"]) * per_order[o["order_id"]] for o in orders.values() if usd_sold(o)) == v["fanout_order_value_usd_cents"]
    assert v["fanout_order_value_usd_cents"] > 3 * v["order_value_usd_cents"]


def test_star_orders_is_the_latest_version_of_each_real_order(data):
    latest = {}
    for row in data["orders"]:
        if row["is_reversal"] or row["restaurant_id"] == "R000000":
            continue
        best = latest.get(row["order_id"])
        if best is None or (row["updated_at"], row["row_id"]) > (best["updated_at"], best["row_id"]):
            latest[row["order_id"]] = row
    assert {o["order_id"]: (o["status"], o["total_amount"]) for o in data["star_orders"]} == {k: (r["status"], r["total_amount"]) for k, r in latest.items()}


# ---- the new columns --------------------------------------------------------------------------------------------------------------------


def test_each_customers_orders_are_numbered_in_time_order_with_the_gap_in_days(data):
    by_customer = defaultdict(list)
    for o in data["star_orders"]:
        by_customer[o["customer_id"]].append(o)
    for orders in by_customer.values():
        orders.sort(key=lambda o: (o["order_ts"], o["order_id"]))
        assert [o["order_number"] for o in orders] == list(range(1, len(orders) + 1))
        assert orders[0]["days_since_prior_order"] is None
        for before, after in zip(orders, orders[1:]):
            assert after["days_since_prior_order"] == (after["order_ts"].date() - before["order_ts"].date()).days


def test_every_version_of_an_order_carries_the_same_new_values_and_test_orders_have_no_number(data):
    seen = defaultdict(set)
    for row in data["orders"]:
        seen[row["order_id"]].add((row["order_number"], row["days_since_prior_order"], row["order_dow"], row["order_hour"]))
        assert (row["order_number"] is None) == (row["restaurant_id"] == "R000000")
    assert all(len(values) == 1 for values in seen.values())


def test_day_and_hour_are_local_and_agree_with_the_calendar(data):
    calendar = {c["d"]: c for c in data["calendar"]}
    assert len(calendar) == len(data["calendar"])
    for d, c in calendar.items():
        assert c["dow"] == d.isoweekday() and c["month"] == d.strftime("%Y-%m") and (d - c["week_start"]).days == d.isoweekday() - 1
    for o in data["star_orders"]:
        assert o["order_dow"] == calendar[o["order_date"]]["dow"] and 0 <= o["order_hour"] <= 23


def test_cart_position_is_a_full_sequence_and_reordered_means_bought_before(data, truth):
    positions = defaultdict(list)
    for i in data["order_items"]:
        positions[i["order_id"]].append(i["add_to_cart_order"])
    assert all(sorted(p) == list(range(1, len(p) + 1)) for p in positions.values())
    orders = {o["order_id"]: o for o in data["star_orders"]}
    lines = sorted(data["star_order_items"], key=lambda i: orders[i["order_id"]]["order_number"])
    first, flagged = {}, 0
    for i in lines:
        o = orders[i["order_id"]]
        key = (o["customer_id"], i["item_id"])
        first.setdefault(key, o["order_number"])
        assert i["reordered"] == (o["order_number"] > first[key])
        flagged += i["reordered"]
    assert flagged == truth["values"]["reordered_lines"] > 0


def test_every_line_points_at_a_menu_item_with_its_name_and_the_orders_restaurant(data):
    menu = {m["item_id"]: m for m in data["menu_items"]}
    assert len(menu) == len(data["menu_items"])
    restaurants = {r["restaurant_id"] for r in data["restaurants"]}
    for i in data["order_items"]:
        assert menu[i["item_id"]]["name"] == i["item_name"]
    orders = {o["order_id"]: o for o in data["star_orders"]}
    for i in data["star_order_items"]:
        recorded = orders[i["order_id"]]["restaurant_id"]
        assert recorded not in restaurants or menu[i["item_id"]]["restaurant_id"] == recorded  # orphan orders are the exception


# ---- the planted traps ------------------------------------------------------------------------------------------------------------------


def test_trap_seven_delivered_orders_have_no_payment_row_and_payments_is_untouched(data):
    charged = {p["order_id"] for p in data["star_payments"] if p["kind"] == "charge"}
    missing = [o for o in data["star_orders"] if o["status"] != "cancelled" and o["order_id"] not in charged]
    assert len(missing) == STAR_TRAPS.orders_without_payment == 7 and {o["status"] for o in missing} == {"delivered"}
    original = {p["order_id"] for p in data["payments"] if p["kind"] == "charge"}
    assert {o["order_id"] for o in missing} <= original


def test_trap_eleven_charges_are_split_in_two_and_add_up_to_the_order_total(data):
    charges = defaultdict(list)
    for p in data["star_payments"]:
        if p["kind"] == "charge":
            charges[p["order_id"]].append(p["amount"])
    split = {k: v for k, v in charges.items() if len(v) > 1}
    original = {p["order_id"]: p["amount"] for p in data["payments"] if p["kind"] == "charge"}
    assert len(split) == STAR_TRAPS.split_payments == 11 and all(len(v) == 2 and min(v) > 0 for v in split.values())
    assert all(sum(v) == original[k] for k, v in split.items())
    assert len({p["payment_id"] for p in data["star_payments"]}) == len(data["star_payments"])


def test_trap_one_restaurant_moved_city_so_as_of_and_current_attribution_differ(data, truth):
    history = defaultdict(list)
    for h in data["restaurants_history"]:
        history[h["restaurant_id"]].append(h)
    moved = {k: sorted(v, key=lambda h: h["valid_from"]) for k, v in history.items() if len(v) > 1}
    planted = truth["moved_restaurant"]
    assert list(moved) == [planted["restaurant_id"]]
    before, after = moved[planted["restaurant_id"]]
    assert before["valid_to"] == after["valid_from"] == date(2025, 7, 2) == date.fromisoformat(planted["moved_on"])
    assert (before["city"], after["city"]) == (planted["old_city"], planted["new_city"]) == ("Boston", "New York")

    as_of, current = Counter(), Counter()
    for o in data["star_orders"]:
        if not usd_sold(o) or o["restaurant_id"] not in history:
            continue
        (then,) = [h for h in history[o["restaurant_id"]] if h["valid_from"] <= o["order_date"] < h["valid_to"]]
        (now,) = [h for h in history[o["restaurant_id"]] if h["valid_to"] == date(9999, 12, 31)]
        as_of[then["city"]] += cents(o["total_amount"])
        current[now["city"]] += cents(o["total_amount"])
    assert dict(as_of) == truth["maps"]["order_value_usd_cents_by_city_as_of"]
    assert dict(current) == truth["maps"]["order_value_usd_cents_by_city_current"]
    shift = truth["values"]["moved_restaurant_value_before_move_usd_cents"]
    assert shift > 0 and as_of["Boston"] - current["Boston"] == shift == current["New York"] - as_of["New York"]


def test_trap_one_category_sits_under_two_cuisines_so_the_bridge_double_counts(data, truth):
    routes = Counter(b["category_id"] for b in data["category_cuisines"])
    (shared,) = [c for c, n in routes.items() if n > 1]
    categories = {c["category_id"]: c for c in data["categories"]}
    assert routes[shared] == 2 and categories[shared]["category"] == SHARED_CATEGORY and len(categories) == len(data["categories"]) == 35
    names = {k["cuisine_id"]: k["cuisine"] for k in data["cuisines"]}
    menu = {m["item_id"]: m["category_id"] for m in data["menu_items"]}
    own, bridged = Counter(), Counter()
    for i in data["star_order_items"]:
        if i["order_status"] == "cancelled":
            continue
        category = menu[i["item_id"]]
        own[names[categories[category]["cuisine_id"]]] += i["quantity"]
        for b in data["category_cuisines"]:
            if b["category_id"] == category:
                bridged[names[b["cuisine_id"]]] += i["quantity"]
    v = truth["values"]
    assert dict(own) == truth["maps"]["items_sold_by_cuisine"] and dict(bridged) == truth["maps"]["items_sold_by_cuisine_through_bridge"]
    assert sum(own.values()) == v["items_sold"] and sum(bridged.values()) - v["items_sold"] == v["shared_category_items_sold"] > 0


def test_trap_thirteen_orders_logged_the_same_event_twice_in_a_day(data, truth):
    per_day = Counter((e["order_id"], e["event_type"], e["event_ts"].date()) for e in data["order_events"])
    assert Counter(per_day.values()) == {1: truth["values"]["star_orders"] - 13, 2: 13}
    assert STAR_TRAPS.duplicate_events == 13 and len({e["event_id"] for e in data["order_events"]}) == len(data["order_events"])


# ---- the draft contract -----------------------------------------------------------------------------------------------------------------


def test_the_contract_is_a_draft_with_nothing_certified():
    doc = star_contract.build()
    assert doc.lifecycle == "draft" and {m.certification for m in doc.contract.metrics} == {"candidate"}
    assert doc.contract.metadata["certification"]["status"].startswith("NOT certified")


def test_the_contract_names_every_column_the_generator_writes_and_no_other(run):
    contract = star_contract.build().contract
    con = duckdb.connect()
    paths = star_contract.sources(run[0])
    for dataset in contract.datasets:
        written = [r[0] for r in con.execute(f"DESCRIBE SELECT * FROM '{paths[dataset.physical_name]}'").fetchall()]
        assert [f.physical_name for f in contract.fields if f.dataset_id == dataset.id] == written, dataset.id
    assert set(STAR_TABLES) <= set(paths)


def test_customer_ids_and_contact_details_are_restricted():
    restricted = {f.id for f in star_contract.build().contract.fields if f.classification == "restricted"}
    assert restricted == {"orders.customer_id", "customers.customer_id", "customers.customer_email", "couriers.courier_phone"}


def test_every_approved_join_is_many_to_one_in_the_data(run):
    contract = star_contract.build().contract
    con = duckdb.connect()
    paths = star_contract.sources(run[0])
    physical = {d.id: paths[d.physical_name] for d in contract.datasets}
    columns = {f.id: f.physical_name for f in contract.fields}
    approved = [j for j in contract.joins if j.approved]
    assert len(approved) == 10 and {j.cardinality for j in approved} == {"many_to_one"}
    for join in approved:
        key = columns[join.to_field_ids[0]]
        assert con.execute(f"SELECT count(*) - count(DISTINCT {key}) FROM '{physical[join.to_dataset_id]}'").fetchone() == (0,), join.id


def test_the_bridge_and_the_history_cannot_be_reached_over_approved_joins():
    joins = star_contract.build().contract.joins
    assert _safe_reachable_datasets("order_items", joins) == {"order_items", "orders", "menu_items", "categories", "cuisines", "restaurants", "couriers", "customers", "calendar"}
    for start in ("order_items", "orders", "payments", "categories"):
        assert not {"category_cuisines", "restaurants_history"} & _safe_reachable_datasets(start, joins)


def test_the_metrics_computed_from_their_own_definitions_give_the_truth(run, truth):
    contract = star_contract.build().contract
    con = duckdb.connect()
    paths = star_contract.sources(run[0])
    columns = {f.id: f.physical_name for f in contract.fields}
    filters = {f.id: f for f in contract.filters}
    ops = {"equals": "=", "not_equals": "<>"}

    def value(metric_id):
        m = next(m for m in contract.metrics if m.id == metric_id)
        path = paths[next(d.physical_name for d in contract.datasets if d.id == m.dataset_id)]
        where = " AND ".join(f"{columns[filters[i].field_id]} {ops[filters[i].operator]} '{filters[i].literal_value}'" for i in m.required_filter_ids) or "true"
        what = {"sum": "sum({})", "count": "count(*)", "count_distinct": "count(DISTINCT {})"}[m.aggregation].format(columns.get(m.measure_field_id))
        return con.execute(f"SELECT {what} FROM '{path}' WHERE {where}").fetchone()[0]

    v = truth["values"]
    assert cents(value("gross_sales")) == v["item_sales_usd_cents"] and value("items_sold") == v["items_sold"]
    assert value("order_count") == v["star_orders"] and cents(value("order_value")) == v["order_value_usd_cents"]
    assert cents(value("amount_charged")) == v["payment_charges_usd_cents"] and value("orders_with_events") == v["orders_placed_distinct"]
