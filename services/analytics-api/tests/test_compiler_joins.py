"""The compiler over several tables (contract v2): joins to the one side, two fact tables, two-level metrics, and what stays refused.

The data is a small food-delivery star with a planted fan-out: orders paid in two parts, and orders with several lines, so a query that joins payments
and lines to each other counts both more than once. Every expected number is worked out here from the plain Python rows, never through the product.
Each answer also goes through the DuckDB gateway (SQL validator included) and the result checks the runtime applies, control totals and all.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from decimal import Decimal
from statistics import median

import duckdb
import pytest

from app.compiler import CompilationError, DuckDBCompilerAdapter
from app.compiler.adapter import DatabricksCompilerAdapter, PostgreSQLCompilerAdapter, SnowflakeCompilerAdapter
from app.execution.duckdb_gateway import DuckDBGateway
from app.execution.gateway import ExecutionLimits
from app.execution.result_validation import run_control_totals, validate_result
from app.execution.validation import validate_read_only_sql
from packages.platform_contracts.analytics_intent import AnalyticalIntent
from packages.platform_contracts.semantic import SemanticContract

# --- the data ----------------------------------------------------------------------------------------------------------------------------------------

CUISINES = [(1, "Italian"), (2, "Thai"), (3, "Mexican")]
RESTAURANTS = [(10, "Roma", 1, "Leeds"), (11, "Napoli", 1, "York"), (20, "Siam", 2, "Leeds"), (30, "Cantina", 3, "York")]
ORDERS = [  # (order_id, restaurant_id, customer_id, status, ordered_at)
    (100, 10, "c1", "delivered", datetime(2026, 1, 5)),
    (101, 10, "c2", "delivered", datetime(2026, 1, 20)),
    (102, 11, "c1", "cancelled", datetime(2026, 2, 2)),
    (103, 20, "c3", "delivered", datetime(2026, 2, 10)),
    (104, 20, "c2", "delivered", datetime(2026, 3, 1)),
    (105, 30, "c4", "delivered", datetime(2026, 3, 3)),  # has lines but no payment row
]
ITEMS = [  # (line_id, order_id, quantity, amount_cents)
    (1, 100, 1, 1000), (2, 100, 2, 500), (3, 100, 1, 250),
    (4, 101, 1, 800),
    (5, 102, 3, 900), (6, 102, 1, 100),
    (7, 103, 2, 1200), (8, 103, 2, 300),
    (9, 104, 5, 2000),
    (10, 105, 1, 700),
    (11, 999, 4, 400),  # a line whose order does not exist
]
PAYMENTS = [  # (payment_id, order_id, paid_cents); orders 100 and 103 are paid in two parts
    (1, 100, 1500), (2, 100, 250),
    (3, 101, 800),
    (4, 102, 1000),
    (5, 103, 900), (6, 103, 600),
    (7, 104, 2000),
]
TABLES = {
    "cuisines": (("cuisine_id", "INTEGER"), ("cuisine", "VARCHAR")),
    "restaurants": (("restaurant_id", "INTEGER"), ("name", "VARCHAR"), ("cuisine_id", "INTEGER"), ("city", "VARCHAR")),
    "orders": (("order_id", "INTEGER"), ("restaurant_id", "INTEGER"), ("customer_id", "VARCHAR"), ("status", "VARCHAR"), ("ordered_at", "TIMESTAMP")),
    "order_items": (("line_id", "INTEGER"), ("order_id", "INTEGER"), ("quantity", "INTEGER"), ("amount_cents", "BIGINT")),
    "payments": (("payment_id", "INTEGER"), ("order_id", "INTEGER"), ("paid_cents", "BIGINT")),
}
ROWS = {"cuisines": CUISINES, "restaurants": RESTAURANTS, "orders": ORDERS, "order_items": ITEMS, "payments": PAYMENTS}

ORDER = {o[0]: o for o in ORDERS}
RESTAURANT = {r[0]: r for r in RESTAURANTS}
CUISINE = dict(CUISINES)


def restaurant_of(order_id):
    return RESTAURANT[ORDER[order_id][1]][1] if order_id in ORDER else None


def cuisine_of(order_id):
    return CUISINE[RESTAURANT[ORDER[order_id][1]][2]] if order_id in ORDER else None


def totals(pairs):
    out = defaultdict(int)
    for key, value in pairs:
        out[key] += value
    return dict(out)


@pytest.fixture(scope="module")
def data(tmp_path_factory):
    directory = tmp_path_factory.mktemp("star")
    con = duckdb.connect()
    sources = {}
    for name, columns in TABLES.items():
        con.execute(f"CREATE TABLE {name} ({', '.join(f'{c} {t}' for c, t in columns)})")
        con.executemany(f"INSERT INTO {name} VALUES ({', '.join('?' * len(columns))})", ROWS[name])
        sources[name] = directory / f"{name}.parquet"
        con.execute(f"COPY {name} TO '{sources[name].as_posix()}' (FORMAT PARQUET)")
    con.close()
    return directory, sources


def naive(data, sql):
    con = duckdb.connect()
    for name, path in data[1].items():
        con.execute(f"CREATE VIEW {name} AS SELECT * FROM read_parquet('{path.as_posix()}')")
    return con.execute(sql).fetchall()


# --- the contract ------------------------------------------------------------------------------------------------------------------------------------


def raw_contract() -> dict:
    owner = ["team"]
    types = {"INTEGER": "integer", "BIGINT": "integer", "VARCHAR": "string", "TIMESTAMP": "timestamp"}
    fields = [{"id": f"{t}.{c}", "dataset_id": t, "physical_name": c, "data_type": types[kind], "classification": "restricted" if c == "customer_id" else "internal"}
              for t, columns in TABLES.items() for c, kind in columns]

    def dimension(i, field, kind="categorical"):
        return {"id": i, "dataset_id": field.split(".")[0], "field_id": field, "dimension_type": kind, "owner_ids": owner}

    def metric(i, dataset, aggregation, measure, key, **extra):
        return {"id": i, "dataset_id": dataset, "aggregation": aggregation, "measure_field_id": measure,
                "grain": {"kind": "row", "key_field_ids": [key]}, "certification": "certified", "owner_ids": owner, **extra}

    def per_order(i, inner, outer, measure="order_items.quantity"):
        return metric(i, "order_items", "per_entity", measure, "order_items.line_id",
                      per_entity={"entity_field_id": "order_items.order_id", "inner_aggregation": inner, "outer_aggregation": outer})

    def join(i, a, b, key):
        return {"id": i, "from_dataset_id": a, "to_dataset_id": b, "from_field_ids": [f"{a}.{key}"], "to_field_ids": [f"{b}.{key}"],
                "cardinality": "many_to_one", "approved": True}

    return {
        "contract_version": "v2",
        "id": "star",
        "tenant_id": "tenant-a",
        "domain": "food",
        "version": "draft-1",
        "owners": [{"id": "team", "display_name": "Team", "owner_type": "team"}],
        "datasets": [{"id": t, "display_name": t, "source_asset_id": t, "physical_name": t, "description": t, "owner_ids": owner} for t in TABLES],
        "fields": fields,
        "dimensions": [
            dimension("cuisine", "cuisines.cuisine"),
            dimension("restaurant", "restaurants.name"),
            dimension("city", "restaurants.city"),
            dimension("status", "orders.status"),
            dimension("ordered_at", "orders.ordered_at", "temporal"),
            dimension("customer", "orders.customer_id"),
            dimension("order_number", "orders.order_id", "identifier"),
            dimension("quantity_band", "order_items.quantity", "numeric"),
        ],
        "metrics": [
            metric("gross_sales", "order_items", "sum", "order_items.amount_cents", "order_items.line_id"),
            metric("lines", "order_items", "count", None, "order_items.line_id"),
            metric("amount_paid", "payments", "sum", "payments.paid_cents", "payments.payment_id"),
            metric("payment_count", "payments", "count", None, "payments.payment_id"),
            metric("order_count", "orders", "count", None, "orders.order_id"),
            per_order("items_per_order", "sum", "average"),
            per_order("median_items_per_order", "sum", "median"),
            per_order("most_lines_in_an_order", "count", "max", None),
        ],
        "joins": [
            join("items_orders", "order_items", "orders", "order_id"),
            join("payments_orders", "payments", "orders", "order_id"),
            join("orders_restaurants", "orders", "restaurants", "restaurant_id"),
            join("restaurants_cuisines", "restaurants", "cuisines", "cuisine_id"),
        ],
    }


def contract(mutate=None) -> SemanticContract:
    raw = raw_contract()
    if mutate:
        mutate(raw)
    return SemanticContract.model_validate(raw)


def intent(metrics, by=(), dataset=None, **extra) -> AnalyticalIntent:
    metrics = [metrics] if isinstance(metrics, str) else metrics
    homes = {m["id"]: m["dataset_id"] for m in raw_contract()["metrics"]}
    return AnalyticalIntent.model_validate({
        "query_id": "q", "tenant_id": "tenant-a", "dataset_id": dataset or homes.get(metrics[0], "order_items"),
        "semantic_contract": {"contract_id": "star", "contract_version": "draft-1"},
        "metrics": [{"metric_id": m} for m in metrics],
        "group_by": [g if isinstance(g, dict) else {"dimension_id": g} for g in by],
        **extra,
    })


def answer(data, question, c=None, compiler=None, policy_values=None):
    """Compile, run through the gateway, and require the runtime's own result checks to accept it."""
    c = c or contract()
    compiler = compiler or DuckDBCompilerAdapter()
    gateway = DuckDBGateway(data[1], allowed_root=data[0])
    plan = compiler.compile(question, c, policy_values)
    result = gateway.execute(plan, limits=ExecutionLimits())
    control = {}
    if question.group_by:
        control = run_control_totals(question, c, compile_plan=lambda i, k: compiler.compile(i, k, policy_values), gateway=gateway, limits=ExecutionLimits())
    report = validate_result(result, plan, question, c, control_totals=control, min_cohort=compiler.min_cohort)
    assert report.acceptable, report.issues
    return plan, result.rows


def by_group(rows):
    return {row[0]: row[1] for row in rows}


def refused(question, code, c=None, compiler=None, match=None):
    with pytest.raises(CompilationError, match=match) as error:
        (compiler or DuckDBCompilerAdapter()).compile(question, c or contract())
    assert error.value.code == code, str(error.value)


# --- joins to the one side ---------------------------------------------------------------------------------------------------------------------------


def test_gross_sales_by_cuisine_through_order_items_is_the_true_total_and_a_naive_join_is_not(data):
    truth = totals((cuisine_of(order_id), cents) for _, order_id, _, cents in ITEMS)
    plan, rows = answer(data, intent("gross_sales", ["cuisine"]))
    assert by_group(rows) == truth
    assert sum(truth.values()) == sum(i[3] for i in ITEMS)  # nothing dropped: the line with no order is in the "no cuisine" group
    assert truth[None] == 400
    assert plan.applied_join_ids == ("items_orders", "orders_restaurants", "restaurants_cuisines")
    assert plan.sql.count("LEFT JOIN") == 3 and "payments" not in plan.sql
    # The trap: reach for the payments of the same orders as well, and every line of a two-payment order counts twice.
    wrong = naive(data, """SELECT c.cuisine, SUM(i.amount_cents) FROM order_items i LEFT JOIN orders o USING (order_id) LEFT JOIN payments p USING (order_id)
                           LEFT JOIN restaurants r USING (restaurant_id) LEFT JOIN cuisines c USING (cuisine_id) GROUP BY 1""")
    assert dict(wrong) != truth
    assert sum(v for _, v in wrong) == sum(cents * max(1, sum(p[1] == o for p in PAYMENTS)) for _, o, _, cents in ITEMS) > sum(truth.values())


def test_a_filter_and_a_time_range_on_joined_tables(data):
    start, end = datetime(2026, 2, 1), datetime(2026, 3, 31)
    question = intent("gross_sales", ["restaurant"], filters=[{"field_id": "orders.status", "operator": "equals", "values": ["delivered"]}],
                      time_range={"dimension_id": "ordered_at", "start": start.isoformat(), "end": end.isoformat()})
    truth = totals((restaurant_of(o), cents) for _, o, _, cents in ITEMS if o in ORDER and ORDER[o][3] == "delivered" and start <= ORDER[o][4] <= end)
    plan, rows = answer(data, question)
    assert by_group(rows) == truth
    assert set(plan.parameters.values()) >= {"delivered"}


def test_a_joined_time_grouping_with_sort_and_limit(data):
    truth = totals((ORDER[o][4].month, cents) for _, o, _, cents in ITEMS if o in ORDER)
    question = intent("gross_sales", [{"dimension_id": "ordered_at", "time_granularity": "month"}],
                      filters=[{"field_id": "order_items.order_id", "operator": "less_than", "values": [900]}],
                      sort=[{"target_kind": "metric", "target_id": "gross_sales", "direction": "desc"}], limit=2)
    _, rows = answer(data, question)
    assert [(r[0].month, r[1]) for r in rows] == sorted(truth.items(), key=lambda kv: -kv[1])[:2]


def test_a_single_table_question_on_a_v2_contract_compiles_as_it_would_on_v1(data):
    plan, rows = answer(data, intent("gross_sales", ["quantity_band"]))
    assert "JOIN" not in plan.sql and not plan.applied_join_ids
    assert by_group(rows) == totals((q, cents) for _, _, q, cents in ITEMS)


def test_an_inner_join_drops_the_rows_with_no_match_and_only_when_the_contract_says_so(data):
    c = contract(lambda raw: raw["joins"][0].update(join_type="inner"))
    plan = DuckDBCompilerAdapter().compile(intent("gross_sales", ["status"]), c)
    assert "INNER JOIN" in plan.sql
    rows = DuckDBGateway(data[1], allowed_root=data[0]).execute(plan, limits=ExecutionLimits()).rows
    assert by_group(rows) == totals((ORDER[o][3], cents) for _, o, _, cents in ITEMS if o in ORDER)
    # The known limit: the ungrouped control total does not need the join, so it still counts the unmatched line, and the runtime blocks the answer.
    with pytest.raises(AssertionError, match="missing_groups_suspected"):
        answer(data, intent("gross_sales", ["status"]), c)


def test_a_one_to_one_join_can_be_walked_either_way(data):
    def one_to_one(raw):
        raw["joins"] = [{"id": "r_c", "from_dataset_id": "cuisines", "to_dataset_id": "restaurants", "from_field_ids": ["cuisines.cuisine_id"],
                         "to_field_ids": ["restaurants.cuisine_id"], "cardinality": "one_to_one", "approved": True}]
        raw["metrics"].append({**raw["metrics"][4], "id": "restaurant_count", "dataset_id": "restaurants",
                               "grain": {"kind": "row", "key_field_ids": ["restaurants.restaurant_id"]}})

    plan = DuckDBCompilerAdapter().compile(intent("restaurant_count", ["cuisine"], dataset="restaurants"), contract(one_to_one))
    assert 'ON d0."cuisine_id" = d1."cuisine_id"' in plan.sql


# --- two fact tables ---------------------------------------------------------------------------------------------------------------------------------


def test_payments_and_items_by_restaurant_are_totalled_apart_and_equal_the_truth(data):
    sold = totals((restaurant_of(o), cents) for _, o, _, cents in ITEMS)
    paid = totals((restaurant_of(o), cents) for _, o, cents in PAYMENTS)
    plan, rows = answer(data, intent(["gross_sales", "amount_paid"], ["restaurant"]))
    assert {r[0]: (r[1], r[2]) for r in rows} == {k: (sold.get(k), paid.get(k)) for k in sold.keys() | paid.keys()}
    assert paid.get("Cantina") is None and sold["Cantina"] == 700  # a restaurant in one fact only is kept, and its missing total is empty, not zero
    assert plan.sql.count("UNION") == 1 and "IS NOT DISTINCT FROM" in plan.sql
    wrong = naive(data, """SELECT r.name, SUM(i.amount_cents), SUM(p.paid_cents) FROM order_items i JOIN payments p USING (order_id)
                           JOIN orders o USING (order_id) JOIN restaurants r USING (restaurant_id) GROUP BY 1""")
    roma = next(r for r in wrong if r[0] == "Roma")
    assert roma[1] != sold["Roma"] and roma[2] != paid["Roma"]


def test_a_count_in_a_group_the_other_fact_lacks_is_zero(data):
    _, rows = answer(data, intent(["gross_sales", "payment_count"], ["restaurant"]))
    got = {r[0]: r[2] for r in rows}
    assert got == {name: sum(1 for _, o, _ in PAYMENTS if restaurant_of(o) == name) for name in got}
    assert got["Cantina"] == 0 and got[None] == 0


def test_two_facts_with_no_grouping_and_with_two_groupings(data):
    _, rows = answer(data, intent(["gross_sales", "amount_paid"]))
    assert rows == ((sum(i[3] for i in ITEMS), sum(p[2] for p in PAYMENTS)),)
    _, rows = answer(data, intent(["amount_paid", "gross_sales"], ["cuisine", "status"], dataset="payments"))
    key = lambda o: (cuisine_of(o), ORDER[o][3] if o in ORDER else None)  # noqa: E731
    paid = totals((key(o), cents) for _, o, cents in PAYMENTS)
    sold = totals((key(o), cents) for _, o, _, cents in ITEMS)
    assert {(r[0], r[1]): (r[2], r[3]) for r in rows} == {k: (paid.get(k), sold.get(k)) for k in paid.keys() | sold.keys()}


def test_three_facts_sorted_by_one_of_them(data):
    question = intent(["order_count", "gross_sales", "amount_paid"], ["city"], dataset="orders",
                      sort=[{"target_kind": "metric", "target_id": "amount_paid", "direction": "desc"}])
    _, rows = answer(data, question)
    city = lambda o: RESTAURANT[ORDER[o][1]][3] if o in ORDER else None  # noqa: E731
    orders = totals((city(o[0]), 1) for o in ORDERS)
    sold = totals((city(o), cents) for _, o, _, cents in ITEMS)
    paid = totals((city(o), cents) for _, o, cents in PAYMENTS)
    assert {r[0]: r[1:] for r in rows} == {k: (orders.get(k, 0), sold.get(k), paid.get(k)) for k in sold}
    assert [r[0] for r in rows] == ["Leeds", "York", None]


def test_a_grouping_only_one_fact_can_reach_is_refused():
    refused(intent(["gross_sales", "amount_paid"], ["quantity_band"]), "unsafe_join", match="no approved many-to-one join path from payments")


def test_a_metrics_own_filter_stays_on_its_own_fact(data):
    def delivered_sales(raw):
        raw["filters"] = [{"id": "big_lines", "dataset_id": "order_items", "field_id": "order_items.amount_cents", "operator": "greater_than",
                           "value_source": "literal", "literal_value": 500}]
        raw["metrics"][0]["required_filter_ids"] = ["big_lines"]

    plan, rows = answer(data, intent(["gross_sales", "amount_paid"]), contract(delivered_sales))
    assert rows == ((sum(i[3] for i in ITEMS if i[3] > 500), sum(p[2] for p in PAYMENTS)),)
    assert plan.applied_filter_ids == ("big_lines",)


def test_with_a_minimum_cohort_a_group_must_be_large_enough_in_every_fact(data):
    plan, rows = answer(data, intent(["gross_sales", "amount_paid"], ["city"]), compiler=DuckDBCompilerAdapter(min_cohort=3))
    city = lambda o: RESTAURANT[ORDER[o][1]][3] if o in ORDER else None  # noqa: E731
    lines = totals((city(o), 1) for _, o, _, _ in ITEMS)
    payments = totals((city(o), 1) for _, o, _ in PAYMENTS)
    assert {r[0] for r in rows} == {k for k in lines if k is not None and lines[k] >= 3 and payments.get(k, 0) >= 3} == {"Leeds"}
    assert plan.sql.count("HAVING COUNT(*) >= 3") == 2


# --- two-level metrics -------------------------------------------------------------------------------------------------------------------------------


def units_per_order(keep=lambda o: True):
    return totals((o, q) for _, o, q, _ in ITEMS if keep(o))


def test_average_items_per_order_equals_the_truth_and_a_plain_average_does_not(data):
    per_order = units_per_order()
    truth = sum(per_order.values()) / len(per_order)
    plan, rows = answer(data, intent("items_per_order"))
    assert rows[0][0] == pytest.approx(truth)
    assert "ada_entity_0" in plan.sql
    assert naive(data, "SELECT AVG(quantity) FROM order_items")[0][0] != pytest.approx(truth)


def test_average_median_and_max_per_order_by_cuisine(data):
    _, rows = answer(data, intent(["items_per_order", "median_items_per_order", "most_lines_in_an_order"], ["cuisine"]))
    lines = totals((o, 1) for _, o, _, _ in ITEMS)
    for cuisine, average, middle, most in rows:
        units = units_per_order(lambda o: cuisine_of(o) == cuisine)
        assert average == pytest.approx(sum(units.values()) / len(units)), cuisine
        assert middle == pytest.approx(median(units.values())), cuisine
        assert most == max(lines[o] for o in units), cuisine
    assert {r[0] for r in rows} == {cuisine_of(o) for _, o, _, _ in ITEMS}


def test_a_two_level_metric_beside_plain_metrics_from_two_facts(data):
    _, rows = answer(data, intent(["gross_sales", "items_per_order", "amount_paid"], ["status"]))
    status = lambda o: ORDER[o][3] if o in ORDER else None  # noqa: E731
    for name, sold, average, paid in rows:
        units = units_per_order(lambda o: status(o) == name)
        assert sold == sum(c for _, o, _, c in ITEMS if status(o) == name)
        assert average == pytest.approx(sum(units.values()) / len(units))
        assert paid == (sum(c for _, o, c in PAYMENTS if status(o) == name) or None)


def test_a_line_with_no_entity_belongs_to_no_entity(data, tmp_path):
    path = tmp_path / "order_items.parquet"
    con = duckdb.connect()
    con.execute(f"COPY (SELECT * FROM read_parquet('{data[1]['order_items'].as_posix()}') UNION ALL SELECT 12, NULL, 50, 1) TO '{path.as_posix()}' (FORMAT PARQUET)")
    plan = DuckDBCompilerAdapter().compile(intent("items_per_order"), contract())
    rows = DuckDBGateway({"order_items": path}, allowed_root=tmp_path).execute(plan, limits=ExecutionLimits()).rows
    assert rows[0][0] == pytest.approx(sum(units_per_order().values()) / len(units_per_order()))


def test_a_minimum_cohort_on_a_two_level_metric_counts_entities(data):
    plan = DuckDBCompilerAdapter(min_cohort=3).compile(intent("items_per_order", ["cuisine"]), contract())
    rows = DuckDBGateway(data[1], allowed_root=data[0]).execute(plan, limits=ExecutionLimits()).rows
    orders = totals((cuisine_of(o), 1) for o in units_per_order())
    assert {r[0] for r in rows} == {k for k, n in orders.items() if n >= 3} == {"Italian"}


# --- what stays refused ------------------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("change", [{"cardinality": "many_to_many"}, {"cardinality": "one_to_many"}, {"approved": False}], ids=["many_to_many", "one_to_many", "unapproved"])
def test_a_many_to_many_a_one_to_many_or_an_unapproved_join_is_refused(change):
    refused(intent("gross_sales", ["status"]), "unsafe_join", contract(lambda raw: raw["joins"][0].update(change)), match="no approved many-to-one join path")


def test_a_join_is_never_walked_from_the_one_side_to_the_many_side():
    refused(intent("order_count", ["quantity_band"]), "unsafe_join", match="no approved many-to-one join path from orders to: order_items")


def test_two_ways_to_the_same_table_are_refused_not_guessed():
    def second_path(raw):
        raw["fields"].append({"id": "order_items.restaurant_id", "dataset_id": "order_items", "physical_name": "restaurant_id", "data_type": "integer"})
        raw["joins"].append({"id": "items_restaurants", "from_dataset_id": "order_items", "to_dataset_id": "restaurants", "from_field_ids": ["order_items.restaurant_id"],
                             "to_field_ids": ["restaurants.restaurant_id"], "cardinality": "many_to_one", "approved": True})

    refused(intent("gross_sales", ["cuisine"]), "ambiguous_join", contract(second_path))
    DuckDBCompilerAdapter().compile(intent("gross_sales", ["status"]), contract(second_path))  # a table only one way away is unaffected


def test_a_join_that_reads_history_is_refused_until_it_can_be_compiled():
    def history(raw):
        raw["fields"] += [{"id": f"restaurants.{n}", "dataset_id": "restaurants", "physical_name": n, "data_type": "date"} for n in ("valid_from", "valid_to")]
        raw["joins"][2]["history"] = {"event_field_id": "orders.ordered_at", "valid_from_field_id": "restaurants.valid_from", "valid_to_field_id": "restaurants.valid_to"}

    refused(intent("gross_sales", ["city"]), "unsafe_join", contract(history), match="history")


def test_a_join_whose_profile_shows_duplicate_keys_is_refused():
    def duplicates(raw):
        raw["joins"][0]["evidence"] = {"from_rows": 11, "from_distinct_keys": 7, "null_key_rows": 0, "orphan_rows": 1, "to_rows": 7, "to_distinct_keys": 6}

    refused(intent("gross_sales", ["status"]), "unsafe_join", contract(duplicates), match="does not support the cardinality")


def test_a_v1_contract_is_not_joined_even_with_an_approved_join():
    def v1(raw):
        raw["contract_version"] = "v1"
        raw["metrics"] = [m for m in raw["metrics"] if m["aggregation"] != "per_entity"]

    with pytest.raises(CompilationError, match="groupings from the intent dataset only"):
        DuckDBCompilerAdapter().compile(intent("gross_sales", ["cuisine"]), contract(v1))
    with pytest.raises(CompilationError, match="metrics from the intent dataset only"):
        DuckDBCompilerAdapter().compile(intent(["gross_sales", "amount_paid"]), contract(v1))


def test_the_intent_dataset_must_be_one_the_metrics_come_from():
    refused(intent("gross_sales", ["status"], dataset="orders"), "unsafe_join", match="intent dataset")


def test_restricted_fields_and_one_row_per_entity_stay_refused_across_a_join():
    refused(intent("gross_sales", ["customer"]), "restricted_field")
    refused(intent("gross_sales", ["status"], filters=[{"field_id": "orders.customer_id", "operator": "equals", "values": ["c1"]}]), "restricted_field")

    def per_customer(raw):
        raw["metrics"].append({"id": "orders_per_customer", "dataset_id": "orders", "aggregation": "per_entity", "grain": {"kind": "row", "key_field_ids": ["orders.order_id"]},
                               "per_entity": {"entity_field_id": "orders.customer_id", "inner_aggregation": "count", "outer_aggregation": "average"}, "owner_ids": ["team"]})

    # Policy P1 (restricted_ids_as_partition_keys, WP-G2) allows a restricted id as the hidden entity of a per-person metric asked on its own: the id
    # is grouped by inside the query, never selected, and the query carries the hidden people count the executor suppresses small groups by.
    # Asked beside another metric, where the count could not follow the value, it stays refused.
    sql = DuckDBCompilerAdapter().compile(intent("orders_per_customer", ["status"], dataset="orders"), contract(per_customer)).sql
    final = sql.split("\n)\n", 1)[1]  # the SELECT after the per-person block: what the query returns
    assert final.startswith("SELECT dimension_0, AVG(ada_value) AS metric_0, COUNT(DISTINCT ada_entity) AS ada_people") and "customer_id" not in final
    refused(intent(["orders_per_customer", "order_count"], dataset="orders"), "restricted_field", contract(per_customer))

    def order_grain(raw):
        raw["metrics"][0]["grain"] = {"kind": "order", "key_field_ids": ["order_items.order_id"]}

    # orders.order_id holds the same value as the grain key order_items.order_id, so grouping by it is one row per order
    refused(intent("gross_sales", ["order_number"]), "compile_error", contract(order_grain), match="grain key")


def policy(targets, **extra):
    return {"id": "p", "target_ids": targets, "classification": "internal", "allowed_purposes": ["analytics"], "owner_ids": ["team"], **extra}


@pytest.mark.parametrize("target", ["restaurants", "restaurants.city", "orders"])
def test_a_policy_on_a_table_only_the_join_reaches_refuses_the_query(target):
    """The policy check upstream looks at what the intent names; it would never see this policy."""
    refused(intent("gross_sales", ["cuisine"]), "policy_on_joined_data", contract(lambda raw: raw.update(policies=[policy([target], classification="confidential")])))


def test_a_policy_the_intent_names_is_applied_to_the_joined_query_with_its_row_filter(data):
    def delivered_only(raw):
        raw["filters"] = [{"id": "delivered", "dataset_id": "orders", "field_id": "orders.status", "operator": "equals", "value_source": "request_context"}]
        raw["policies"] = [policy(["gross_sales", "orders"], required_filter_ids=["delivered"])]

    plan, rows = answer(data, intent("gross_sales", ["quantity_band"]), contract(delivered_only), policy_values={"delivered": "delivered"})
    assert plan.applied_filter_ids == ("delivered",) and plan.applied_join_ids == ("items_orders",)  # the filter alone needs the join
    assert by_group(rows) == totals((q, c) for _, o, q, c in ITEMS if o in ORDER and ORDER[o][3] == "delivered")
    with pytest.raises(CompilationError, match="missing policy value"):
        DuckDBCompilerAdapter().compile(intent("gross_sales", ["quantity_band"]), contract(delivered_only))


@pytest.mark.parametrize("adapter, dialect", [(DuckDBCompilerAdapter(), "duckdb"), (SnowflakeCompilerAdapter(), "snowflake"), (DatabricksCompilerAdapter(), "databricks"),
                                              (PostgreSQLCompilerAdapter(), "postgres")])
def test_every_dialect_produces_sql_the_read_only_validator_accepts(adapter, dialect):
    metrics = ["gross_sales", "amount_paid", "items_per_order"]
    plan = adapter.compile(intent(metrics, ["cuisine"]), contract())
    validate_read_only_sql(plan.sql, dialect=dialect, allowed_tables=list(TABLES), case_sensitive_quoted=dialect == "postgres")
    assert adapter.compile(intent(metrics, ["cuisine"]), contract()) == plan  # deterministic


def test_a_median_of_per_entity_values_is_refused_on_postgres_which_has_no_median():
    with pytest.raises(CompilationError, match="PostgreSQL"):
        PostgreSQLCompilerAdapter().compile(intent("median_items_per_order"), contract())


def test_amounts_stay_exact(data):
    _, rows = answer(data, intent("amount_paid", ["cuisine"]))
    assert all(isinstance(r[1], (int, Decimal)) for r in rows)
