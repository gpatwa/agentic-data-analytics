"""The standard path's join guard (stage J1, `docs/design/ANALYTICAL_COVERAGE_DESIGN.md`): tables join only on certified keys, and no sum or
average is inflated by a join that repeats rows."""

from __future__ import annotations

import json

import duckdb
import pytest

from app.execution.gateway import QueryRejected
from app.execution.join_guard import CertifiedJoin, check_joins

TABLES = {
    "orders": ["order_id", "restaurant_id", "total"],
    "order_items": ["order_id", "item_id", "qty", "price"],
    "restaurants": ["restaurant_id", "cuisine"],
    "payments": ["order_id", "amount"],
}
JOINS = (
    CertifiedJoin("orders", ("restaurant_id",), "restaurants", ("restaurant_id",), "many_to_one"),
    CertifiedJoin("order_items", ("order_id",), "orders", ("order_id",), "many_to_one"),
    CertifiedJoin("payments", ("order_id",), "orders", ("order_id",), "many_to_one"),
)

ALLOWED = {
    "a dimension join": "SELECT r.cuisine, sum(o.total) AS t FROM orders o JOIN restaurants r ON o.restaurant_id = r.restaurant_id GROUP BY 1",
    "the same join written with USING": "SELECT cuisine, sum(total) AS t FROM orders JOIN restaurants USING (restaurant_id) GROUP BY 1",
    "the key written the other way round": "SELECT r.cuisine, sum(o.total) AS t FROM restaurants r JOIN orders o ON r.restaurant_id = o.restaurant_id GROUP BY 1",
    "two hops (snowflake)": "SELECT r.cuisine, sum(i.qty) AS q FROM order_items i JOIN orders o ON i.order_id = o.order_id "
                            "JOIN restaurants r ON o.restaurant_id = r.restaurant_id GROUP BY 1",
    "a sum over the many side": "SELECT sum(i.qty) AS q FROM orders o JOIN order_items i ON o.order_id = i.order_id",
    "a distinct count, MIN and MAX over the one side": "SELECT count(DISTINCT o.order_id) AS n, max(o.total) AS m FROM orders o JOIN order_items i ON o.order_id = i.order_id",
    "aggregating the many side first": "WITH i AS (SELECT order_id, sum(qty) AS q FROM order_items GROUP BY 1) "
                                       "SELECT sum(o.total) AS t, sum(i.q) AS q FROM orders o JOIN i ON o.order_id = i.order_id",
    "one table": "SELECT sum(total) AS t FROM orders",
    "a left join on a certified key": "SELECT r.cuisine, count(o.order_id) AS n FROM restaurants r LEFT JOIN orders o ON o.restaurant_id = r.restaurant_id GROUP BY 1",
}
REFUSED = {
    "a sum over the one side (fan-out)": ("SELECT sum(o.total) AS t FROM orders o JOIN order_items i ON o.order_id = i.order_id", "would count each orders row"),
    "the same with the tables listed the other way": ("SELECT sum(o.total) AS t FROM order_items i JOIN orders o ON i.order_id = o.order_id", "would count each orders row"),
    "an average over the one side": ("SELECT avg(o.total) AS a FROM orders o JOIN order_items i ON o.order_id = i.order_id", "would count each orders row"),
    "a non-distinct count of a one-side column": ("SELECT count(o.total) AS n FROM orders o JOIN order_items i ON o.order_id = i.order_id", "would count each orders row"),
    "a window sum over the one side": ("SELECT sum(o.total) OVER () AS t FROM orders o JOIN order_items i ON o.order_id = i.order_id", "would count each orders row"),
    "two facts on one dimension (chasm)": ("SELECT sum(i.qty) AS q FROM order_items i JOIN orders o ON i.order_id = o.order_id JOIN payments p ON p.order_id = o.order_id",
                                           "would count each order_items row"),
    "a cross join": ("SELECT count(*) AS n FROM orders CROSS JOIN restaurants", "cross join"),
    "a comma-separated list of tables": ("SELECT count(*) AS n FROM orders, restaurants", "cross join"),
    "a join on a column that is not the key": ("SELECT count(*) AS n FROM orders o JOIN restaurants r ON o.total = r.restaurant_id", "is not a certified join"),
    "a self-join": ("SELECT count(*) AS n FROM order_items a JOIN order_items b ON a.order_id = b.order_id", "is not a certified join"),
    "a join with no key at all": ("SELECT count(*) AS n FROM orders o JOIN restaurants r ON o.total > 5", "not on a certified key"),
}


@pytest.mark.parametrize("sql", ALLOWED.values(), ids=ALLOWED.keys())
def test_joins_on_certified_keys_that_do_not_repeat_rows_pass(sql):
    check_joins(sql, TABLES, JOINS)


@pytest.mark.parametrize(("sql", "words"), REFUSED.values(), ids=REFUSED.keys())
def test_unsafe_joins_are_refused_with_the_reason(sql, words):
    with pytest.raises(QueryRejected, match=words):
        check_joins(sql, TABLES, JOINS)


def test_the_refused_fan_out_really_inflates_the_total_and_the_allowed_form_does_not():
    con = duckdb.connect()
    con.execute("CREATE TABLE orders AS SELECT * FROM (VALUES (1, 10, 100.0), (2, 10, 50.0)) t(order_id, restaurant_id, total)")
    con.execute("CREATE TABLE order_items AS SELECT * FROM (VALUES (1, 1, 1, 1.0), (1, 2, 2, 1.0), (1, 3, 1, 1.0), (2, 4, 1, 1.0)) t(order_id, item_id, qty, price)")
    true_total = 150.0
    inflated = con.execute(REFUSED["a sum over the one side (fan-out)"][0]).fetchone()[0]
    fixed = con.execute(ALLOWED["aggregating the many side first"]).fetchone()[0]
    assert inflated == 350.0 != true_total and fixed == true_total


def test_a_contract_with_no_joins_refuses_any_join_between_tables():
    with pytest.raises(QueryRejected, match="certified joins: none"):
        check_joins(ALLOWED["a dimension join"], TABLES, ())


def test_many_to_many_joins_are_refused():
    m2m = (CertifiedJoin("orders", ("restaurant_id",), "restaurants", ("restaurant_id",), "many_to_many"),)
    with pytest.raises(QueryRejected, match="many to many"):
        check_joins(ALLOWED["a dimension join"], TABLES, m2m)


def _contract_with_joins():
    from reference_stack import e2e_online_retail as retail

    from packages.platform_contracts.semantic import SemanticRegistryDocument

    raw = retail.contract(3)
    c = raw["contract"]
    c["datasets"].append({"id": "products", "display_name": "Products", "source_asset_id": "orii.products", "physical_name": "products", "description": "One row per stock code.", "owner_ids": [c["owners"][0]["id"]]})
    c["fields"] += [{"id": "products.stock_code", "dataset_id": "products", "physical_name": "stock_code", "data_type": "string", "classification": "internal"},
                    {"id": "products.customer_id", "dataset_id": "products", "physical_name": "customer_id", "data_type": "string", "classification": "restricted"}]
    c["joins"] = [
        {"id": "lines_products", "from_dataset_id": "lines", "to_dataset_id": "products", "from_field_ids": ["lines.stock_code"], "to_field_ids": ["products.stock_code"],
         "cardinality": "many_to_one", "approved": True},
        {"id": "draft_join", "from_dataset_id": "lines", "to_dataset_id": "products", "from_field_ids": ["lines.country"], "to_field_ids": ["products.stock_code"],
         "cardinality": "many_to_one", "approved": False},
        {"id": "hidden_key", "from_dataset_id": "lines", "to_dataset_id": "products", "from_field_ids": ["lines.customer_id"], "to_field_ids": ["products.customer_id"],
         "cardinality": "many_to_one", "approved": True},
    ]
    return SemanticRegistryDocument.model_validate({**raw, "lifecycle": "certified"})


def test_only_approved_joins_without_hidden_keys_are_certified_and_put_in_the_prompt_definitions():
    from app.context.registry_context import certified_definitions, certified_joins

    doc = _contract_with_joins()
    assert certified_joins(doc) == (CertifiedJoin("online_retail_ii", ("stock_code",), "products", ("stock_code",), "many_to_one"),)
    defs = json.loads(certified_definitions(doc))
    assert defs["joins"] == ["online_retail_ii.stock_code = products.stock_code (many online_retail_ii rows to one products row)"]
    assert "customer_id" not in certified_definitions(doc)


def test_the_prompt_states_the_join_rules():
    from app.runtime.standard_answers import Column, TenantData, build_prompt

    prompt = build_prompt("Sales by cuisine?", TenantData(gateway=None, tables={"orders": (Column("total", "DOUBLE"),)}))
    assert "Join tables only with JOIN ... ON a certified join" in prompt and "aggregate any table that has many rows per row of it in a WITH step" in prompt


def test_a_sum_in_a_step_that_also_reads_a_series_is_refused_and_aggregating_first_passes():
    for sql in ("SELECT sum(o.total) AS t FROM orders o CROSS JOIN range(3) r(i)",
                "SELECT sum(o.total) AS t FROM range(3) r(i), orders o",
                "SELECT mode(o.total) AS m FROM orders o JOIN generate_series(1, 3) r(i) ON true"):
        with pytest.raises(QueryRejected, match="series"):
            check_joins(sql, TABLES, JOINS)
    check_joins("WITH d AS (SELECT order_id, sum(total) AS t FROM orders GROUP BY 1) "
                "SELECT r.i, sum(d.t) AS t FROM range(3) r(i) LEFT JOIN d ON d.order_id = r.i GROUP BY 1", TABLES, JOINS)
    check_joins("SELECT count(*) AS n FROM orders o CROSS JOIN range(3) r(i)", TABLES, JOINS)


def test_a_mode_over_the_one_side_of_a_join_is_refused():
    with pytest.raises(QueryRejected, match="would count each orders row"):
        check_joins("SELECT mode(o.total) AS m FROM orders o JOIN order_items i ON o.order_id = i.order_id", TABLES, JOINS)
