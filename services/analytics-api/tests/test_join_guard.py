"""The standard path's join guard (stage J1, `docs/design/ANALYTICAL_COVERAGE_DESIGN.md`): tables join only on certified keys, and no sum or
average is inflated by a join that repeats rows."""

from __future__ import annotations

import json

import duckdb
import pytest

from app.execution.gateway import QueryRejected
from app.execution.join_guard import CertifiedJoin, SelfJoinKey, check_joins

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
    assert defs["joins"] == ["online_retail_ii.stock_code = products.stock_code (many online_retail_ii rows to one products row; LEFT JOIN: every "
                             "online_retail_ii row is kept, with NULLs where no products row matches)"]
    assert "customer_id" not in certified_definitions(doc)


def test_the_prompt_states_the_join_rules():
    from app.runtime.standard_answers import Column, TenantData, build_prompt

    prompt = build_prompt("Sales by cuisine?", TenantData(gateway=None, tables={"orders": (Column("total", "DOUBLE"),)}))
    assert "Join tables only with JOIN ... ON a certified join" in prompt and "aggregate any table that has many rows per row of it in a WITH step" in prompt
    assert "for a LEFT join, start FROM its first table and LEFT JOIN the second, so rows with no match stay" in prompt


def test_a_sum_in_a_step_that_also_reads_a_series_is_refused_and_aggregating_first_passes():
    for sql in ("SELECT sum(o.total) AS t FROM orders o CROSS JOIN range(3) r(i)",
                "SELECT sum(o.total) AS t FROM range(3) r(i), orders o",
                "SELECT mode(o.total) AS m FROM orders o JOIN generate_series(1, 3) r(i) ON true"):
        with pytest.raises(QueryRejected, match="series"):
            check_joins(sql, TABLES, JOINS)
    check_joins("WITH d AS (SELECT order_id, sum(total) AS t FROM orders GROUP BY 1) "
                "SELECT r.i, sum(d.t) AS t FROM range(3) r(i) LEFT JOIN d ON d.order_id = r.i GROUP BY 1", TABLES, JOINS)
    check_joins("SELECT count(*) AS n FROM orders o CROSS JOIN range(3) r(i)", TABLES, JOINS)


def test_a_percentile_written_within_group_over_the_one_side_is_refused():
    with pytest.raises(QueryRejected, match="percentile_cont over orders.total would count each orders row"):
        check_joins("SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY o.total) AS m FROM orders o JOIN order_items i ON o.order_id = i.order_id", TABLES, JOINS)


def test_a_mode_over_the_one_side_of_a_join_is_refused():
    with pytest.raises(QueryRejected, match="would count each orders row"):
        check_joins("SELECT mode(o.total) AS m FROM orders o JOIN order_items i ON o.order_id = i.order_id", TABLES, JOINS)


# WP-B2: self-joins on a certified self-join key (owner approval `standard_sql_j1b_self_joins_recursion`, 2026-12-09).
SELF_KEYS = (SelfJoinKey("order_items", ("order_id",)),)
PAIRS = ("SELECT a.item_id AS x, b.item_id AS y, count(DISTINCT a.order_id) AS orders FROM order_items a "
         "JOIN order_items b ON a.order_id = b.order_id AND a.item_id < b.item_id GROUP BY 1, 2")
SELF_ALLOWED = {
    "pairs within an order": PAIRS,
    "written with USING": "SELECT count(*) AS n FROM order_items a JOIN order_items b USING (order_id)",
    "pairs counted in a later step": f"WITH p AS ({PAIRS}) SELECT x, y, orders FROM p ORDER BY orders DESC",
    "counting the pairs of a WITH step": "WITH p AS (SELECT a.order_id FROM order_items a JOIN order_items b ON a.order_id = b.order_id) SELECT count(*) AS n FROM p",
    "a sum in a step that does not read the self-join": "WITH p AS (SELECT a.order_id FROM order_items a JOIN order_items b ON a.order_id = b.order_id), "
                                                      "s AS (SELECT sum(qty) AS q FROM order_items) SELECT s.q FROM s",
}
SELF_REFUSED = {
    "a sum over the left side": ("SELECT sum(a.qty) AS q FROM order_items a JOIN order_items b ON a.order_id = b.order_id", "self-join"),
    "a sum over the right side": ("SELECT sum(b.price) AS p FROM order_items a JOIN order_items b ON a.order_id = b.order_id", "self-join"),
    "a sum of a constant": ("SELECT sum(1) AS n FROM order_items a JOIN order_items b ON a.order_id = b.order_id", "self-join"),
    "an average": ("SELECT avg(a.qty) AS q FROM order_items a JOIN order_items b ON a.order_id = b.order_id", "self-join"),
    "a non-distinct count of a column": ("SELECT count(a.qty) AS q FROM order_items a JOIN order_items b ON a.order_id = b.order_id", "self-join"),
    "a sum over another table in the same step": ("SELECT sum(o.total) AS t FROM orders o JOIN order_items a ON a.order_id = o.order_id "
                                                  "JOIN order_items b ON a.order_id = b.order_id", "would count each orders row"),
    "a percentile written WITHIN GROUP": ("SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY a.qty) AS m FROM order_items a "
                                          "JOIN order_items b ON a.order_id = b.order_id", "self-join"),
    "a sum moved into a later step": ("WITH p AS (SELECT a.qty AS q FROM order_items a JOIN order_items b ON a.order_id = b.order_id) "
                                      "SELECT sum(q) AS q FROM p", "self-join"),
    "a sum moved two steps later": ("WITH p AS (SELECT a.qty AS q FROM order_items a JOIN order_items b ON a.order_id = b.order_id), "
                                    "r AS (SELECT q FROM p) SELECT sum(q) AS q FROM r", "self-join"),
    "a sum around a subquery": ("SELECT sum(q) AS q FROM (SELECT a.qty AS q FROM order_items a JOIN order_items b ON a.order_id = b.order_id) s", "self-join"),
    "another column": ("SELECT count(*) AS n FROM order_items a JOIN order_items b ON a.item_id = b.item_id", "is not a certified join"),
    "the key plus another column": ("SELECT count(*) AS n FROM order_items a JOIN order_items b ON a.order_id = b.order_id AND a.qty = b.qty", "is not a certified join"),
    "two different columns": ("SELECT count(*) AS n FROM order_items a JOIN order_items b ON a.order_id = b.item_id", "is not a certified join"),
    "the key inside an OR": ("SELECT count(*) AS n FROM order_items a JOIN order_items b ON a.order_id = b.order_id OR a.qty > 0", "is not a certified join"),
    "the key inside a NOT": ("SELECT count(*) AS n FROM order_items a JOIN order_items b ON NOT (a.order_id = b.order_id)", "is not a certified join"),
    "only an inequality": ("SELECT count(*) AS n FROM order_items a JOIN order_items b ON a.item_id < b.item_id", "not on a certified key"),
    "a table with no self-join key": ("SELECT count(*) AS n FROM orders a JOIN orders b ON a.order_id = b.order_id", "is not a certified join"),
}


@pytest.mark.parametrize("sql", SELF_ALLOWED.values(), ids=SELF_ALLOWED.keys())
def test_a_self_join_on_a_certified_key_passes(sql):
    check_joins(sql, TABLES, JOINS, self_join_keys=SELF_KEYS)


@pytest.mark.parametrize(("sql", "words"), SELF_REFUSED.values(), ids=SELF_REFUSED.keys())
def test_other_self_joins_and_sums_over_them_are_refused(sql, words):
    with pytest.raises(QueryRejected, match=words):
        check_joins(sql, TABLES, JOINS, self_join_keys=SELF_KEYS)


def test_the_same_pairs_query_is_refused_when_the_key_is_not_certified():
    with pytest.raises(QueryRejected, match="certified self-join keys: none"):
        check_joins(PAIRS, TABLES, JOINS)


# A WITH step or a subquery is traced to the base tables it reads (security review of decision 5, item 5): joining two sides that read the
# same table is a self-join of that table and needs its certified self-join key, however the query wraps it. F1_PAIRS has the shape of the WP-F1
# pairs query (`docs/evaluation/pattern-question-sets-f1-report.md`, P29), which the WITH step let through before.
F1_PAIRS = ("WITH oc AS (SELECT DISTINCT i.order_id, r.cuisine FROM order_items i JOIN orders o ON o.order_id = i.order_id "
            "JOIN restaurants r ON r.restaurant_id = o.restaurant_id) "
            "SELECT a.cuisine, b.cuisine AS other, count(*) AS orders FROM oc a JOIN oc b ON a.order_id = b.order_id AND a.cuisine < b.cuisine "
            "GROUP BY 1, 2 ORDER BY orders DESC, 1, 2 LIMIT 1")
STEP_REFUSED = {
    "a WITH step joined to its own base table": "WITH s AS (SELECT order_id, item_id FROM order_items) "
                                                "SELECT count(*) AS n FROM order_items i JOIN s ON s.item_id = i.item_id",
    "the base table joined to a WITH step over it": "WITH s AS (SELECT item_id FROM order_items) SELECT count(*) AS n FROM s JOIN order_items i ON s.item_id = i.item_id",
    "two WITH steps over the same table": "WITH s AS (SELECT order_id, item_id FROM order_items), t AS (SELECT item_id, qty FROM order_items) "
                                          "SELECT count(*) AS n FROM s JOIN t ON s.item_id = t.item_id",
    "a nested WITH": "WITH s AS (WITH u AS (SELECT * FROM order_items) SELECT item_id FROM u) SELECT count(*) AS n FROM s a JOIN s b ON a.item_id = b.item_id",
    "a step that reads another step": "WITH u AS (SELECT * FROM orders), s AS (SELECT order_id FROM u) SELECT count(*) AS n FROM s a JOIN s b ON a.order_id = b.order_id",
    "a subquery": "SELECT count(*) AS n FROM order_items a JOIN (SELECT * FROM order_items) b ON a.qty = b.qty",
    "a step named like its table": "WITH order_items AS (SELECT * FROM order_items) SELECT count(*) AS n FROM order_items a JOIN order_items b ON a.qty = b.qty",
    "a column renamed to the key's name": "WITH s AS (SELECT item_id AS order_id FROM order_items) SELECT count(*) AS n FROM s a JOIN s b ON a.order_id = b.order_id",
    "a column list renamed to the key's name": "WITH s(order_id) AS (SELECT item_id FROM order_items) SELECT count(*) AS n FROM s a JOIN s b ON a.order_id = b.order_id",
    "a computed key": "WITH s AS (SELECT order_id + 1 AS order_id FROM order_items) SELECT count(*) AS n FROM s a JOIN s b ON a.order_id = b.order_id",
    "the key plus another column": "WITH s AS (SELECT order_id, qty FROM order_items) SELECT count(*) AS n FROM s a JOIN s b ON a.order_id = b.order_id AND a.qty = b.qty",
    "the key inside an OR": "WITH s AS (SELECT order_id, qty FROM order_items) SELECT count(*) AS n FROM s a JOIN s b ON a.order_id = b.order_id OR a.qty > 0",
    "a cross join": "WITH s AS (SELECT order_id FROM order_items) SELECT count(*) AS n FROM s a CROSS JOIN s b",
    "a comma-separated list": "WITH s AS (SELECT order_id FROM order_items) SELECT count(*) AS n FROM s a, order_items b",
    "steps grouped by more columns than the join uses": "WITH a AS (SELECT order_id, item_id, sum(qty) AS q FROM order_items GROUP BY 1, 2) "
                                                        "SELECT count(*) AS n FROM a JOIN a b ON a.item_id = b.item_id",
    "DISTINCT rows joined on part of them": "WITH s AS (SELECT DISTINCT order_id, item_id FROM order_items) SELECT count(*) AS n FROM s a JOIN s b ON a.item_id = b.item_id",
    "a grouped step matched only inside an OR": "WITH a AS (SELECT item_id, sum(qty) AS q FROM order_items GROUP BY 1) "
                                                "SELECT count(*) AS n FROM a JOIN order_items i ON a.item_id = i.item_id OR i.qty > 0",
}
STEP_ALLOWED = {
    "a WITH step joined to a different table on a certified join": "WITH i AS (SELECT order_id, sum(qty) AS q FROM order_items GROUP BY 1) "
                                                                   "SELECT sum(o.total) AS t FROM orders o JOIN i ON o.order_id = i.order_id",
    "a WITH step self-joined on the certified key": "WITH s AS (SELECT DISTINCT order_id, item_id FROM order_items) "
                                                    "SELECT a.item_id AS x, b.item_id AS y, count(*) AS n FROM s a JOIN s b ON a.order_id = b.order_id "
                                                    "AND a.item_id < b.item_id GROUP BY 1, 2",
    "the same written with USING": "WITH s AS (SELECT order_id, item_id FROM order_items) SELECT count(*) AS n FROM s a JOIN s b USING (order_id)",
    "a subquery joined to its table on the certified key": "SELECT count(*) AS n FROM order_items a JOIN (SELECT order_id FROM order_items) b ON a.order_id = b.order_id",
    "two steps grouped by the join column (WP-F1 P21: two months per city)": "WITH a AS (SELECT restaurant_id, count(*) AS n FROM orders WHERE total > 5 GROUP BY 1), "
        "b AS (SELECT restaurant_id, count(*) AS n FROM orders WHERE total <= 5 GROUP BY restaurant_id) "
        "SELECT a.restaurant_id, b.n - a.n AS d FROM a JOIN b ON a.restaurant_id = b.restaurant_id",
    "a one-row total joined to rows of the same table": "WITH t AS (SELECT sum(total) AS t FROM orders) SELECT o.order_id, o.total / t.t AS share FROM orders o CROSS JOIN t",
    "WITH RECURSIVE joining a table to its own name": "WITH RECURSIVE r AS (SELECT order_id, 0 AS depth FROM orders UNION ALL SELECT o.order_id, r.depth + 1 "
                                                      "FROM orders o JOIN r ON o.order_id = r.order_id WHERE r.depth < 5) SELECT count(*) AS n FROM r",
}


@pytest.mark.parametrize("sql", STEP_REFUSED.values(), ids=STEP_REFUSED.keys())
def test_a_self_join_through_a_with_step_or_subquery_needs_a_certified_key(sql):
    with pytest.raises(QueryRejected, match="to itself"):
        check_joins(sql, TABLES, JOINS, self_join_keys=SELF_KEYS)


@pytest.mark.parametrize("sql", STEP_ALLOWED.values(), ids=STEP_ALLOWED.keys())
def test_with_steps_on_a_certified_key_or_over_different_tables_pass(sql):
    check_joins(sql, TABLES, JOINS, self_join_keys=SELF_KEYS)


def test_the_f1_pairs_query_is_refused_with_no_self_join_key_and_a_sum_over_a_keyed_step_self_join_still_is():
    with pytest.raises(QueryRejected, match="certified self-join keys: none"):
        check_joins(F1_PAIRS, TABLES, JOINS)
    with pytest.raises(QueryRejected, match="self-join would count each row"):
        check_joins("WITH s AS (SELECT order_id, qty FROM order_items) SELECT sum(a.qty) AS q FROM s a JOIN s b ON a.order_id = b.order_id",
                    TABLES, JOINS, self_join_keys=SELF_KEYS)


def test_self_join_keys_come_from_the_certification_record_and_never_use_a_hidden_column():
    from app.context.registry_context import certified_definitions, certified_self_join_keys
    from packages.platform_contracts.semantic import SemanticRegistryDocument

    raw = _contract_with_joins().model_dump(mode="json")
    assert certified_self_join_keys(SemanticRegistryDocument.model_validate(raw)) == ()
    raw["contract"]["metadata"].setdefault("certification", {})["self_join_keys"] = [
        {"dataset_id": "lines", "field_ids": ["lines.invoice_no"]},
        {"dataset_id": "lines", "field_ids": ["lines.customer_id"]},  # restricted
        {"dataset_id": "lines", "field_ids": ["products.stock_code"]},  # a field of another table
        {"dataset_id": "nowhere", "field_ids": ["lines.invoice_no"]},
        {"dataset_id": "lines", "field_ids": []},
    ]
    document = SemanticRegistryDocument.model_validate(raw)
    assert certified_self_join_keys(document) == (SelfJoinKey("online_retail_ii", ("invoice_no",)),)
    assert json.loads(certified_definitions(document))["self_joins"] == [SelfJoinKey("online_retail_ii", ("invoice_no",)).describe()]


@pytest.mark.parametrize("certified", [True, False], ids=["certified", "not certified"])
def test_product_pairs_through_the_standard_service_need_the_certified_key(tmp_path, certified):
    from types import SimpleNamespace

    from app.execution.duckdb_gateway import DuckDBGateway
    from app.runtime.standard_answers import StandardAnswerService, TenantData, describe_parquet

    lines = [("i1", "A"), ("i1", "B"), ("i1", "C"), ("i2", "A"), ("i2", "B"), ("i3", "C")]
    path = tmp_path / "lines.parquet"
    con = duckdb.connect()
    con.execute("CREATE TABLE lines (invoice_no VARCHAR, stock_code VARCHAR)")
    con.executemany("INSERT INTO lines VALUES (?, ?)", lines)
    con.execute(f"COPY lines TO '{path.as_posix()}' (FORMAT PARQUET)")
    sql = ("SELECT a.stock_code AS x, b.stock_code AS y, count(DISTINCT a.invoice_no) AS n FROM lines a "
           "JOIN lines b ON a.invoice_no = b.invoice_no AND a.stock_code < b.stock_code GROUP BY 1, 2 ORDER BY 1, 2")
    data = TenantData(gateway=DuckDBGateway({"lines": path}, allowed_root=tmp_path, isolated=True), tables=describe_parquet({"lines": path}),
                      self_join_keys=(SelfJoinKey("lines", ("invoice_no",)),) if certified else ())

    class Recorded:
        def complete_json(self, *, prompt, schema, max_tokens):
            return {"sql": sql, "reading": "recorded"}

    record = StandardAnswerService(lambda _rid: Recorded(), lambda _tenant: data)._make(SimpleNamespace(request_text="Which pairs?", request_id="t:1"), data)
    if not certified:
        assert record.status == "rejected" and "certified self-join keys: none" in record.reason
        return
    baskets = {i: {c for j, c in lines if j == i} for i, _ in lines}
    pairs = sorted({(x, y) for codes in baskets.values() for x in codes for y in codes if x < y})
    assert [tuple(r) for r in record.result.rows] == [(x, y, sum(1 for codes in baskets.values() if {x, y} <= codes)) for x, y in pairs]


def test_a_list_or_string_agg_over_the_one_side_of_a_join_is_refused():
    """`length(list(x))` is a count, so it is inflated by a repeated row like any other (owner approval `standard_sql_list_string_agg_in_with`)."""
    for call in ("array_agg(o.total)", "string_agg(CAST(o.total AS VARCHAR), ',')"):
        with pytest.raises(QueryRejected):
            check_joins(f"WITH a AS (SELECT {call} AS l FROM orders o JOIN order_items i ON o.order_id = i.order_id) SELECT length(l) AS n FROM a", TABLES, JOINS)


# Unmatched rows (P03, 2026-12-17): a certified left join keeps the rows with no match. Where the contract's join evidence records such rows,
# an inner join grouped by the other table's columns drops them, so it is refused. Without evidence, or without that grouping, it is not.
ORPHANS = (
    CertifiedJoin("orders", ("restaurant_id",), "restaurants", ("restaurant_id",), "many_to_one", unmatched_rows=12),
    CertifiedJoin("order_items", ("order_id",), "orders", ("order_id",), "many_to_one"),
)
KEEPS_UNMATCHED = {
    "the left join from the fact": "SELECT r.cuisine, sum(o.total) AS t FROM orders o LEFT JOIN restaurants r ON o.restaurant_id = r.restaurant_id GROUP BY 1",
    "the same as a right join": "SELECT r.cuisine, sum(o.total) AS t FROM restaurants r RIGHT JOIN orders o ON o.restaurant_id = r.restaurant_id GROUP BY r.cuisine",
    "an inner join grouped by the fact's own column": "SELECT o.order_id, sum(o.total) AS t FROM orders o JOIN restaurants r ON o.restaurant_id = r.restaurant_id "
                                                      "WHERE r.cuisine = 'thai' GROUP BY o.order_id",
    "every restaurant, including those with no orders (a choice)": "SELECT r.cuisine, count(o.order_id) AS n FROM restaurants r LEFT JOIN orders o "
                                                                    "ON o.restaurant_id = r.restaurant_id GROUP BY 1",
    "a full join": "SELECT r.cuisine, sum(o.total) AS t FROM orders o FULL JOIN restaurants r ON o.restaurant_id = r.restaurant_id GROUP BY 1",
    "two hops, the inner join on a join with no evidence": "SELECT r.cuisine, sum(i.qty) AS q FROM order_items i JOIN orders o ON i.order_id = o.order_id "
                                                           "LEFT JOIN restaurants r ON o.restaurant_id = r.restaurant_id GROUP BY r.cuisine",
}
DROPS_UNMATCHED = {
    "an inner join grouped by the dimension": "SELECT r.cuisine, sum(o.total) AS t FROM orders o JOIN restaurants r ON o.restaurant_id = r.restaurant_id GROUP BY r.cuisine",
    "grouped by position": "SELECT r.cuisine, sum(o.total) AS t FROM orders o JOIN restaurants r ON o.restaurant_id = r.restaurant_id GROUP BY 1",
    "grouped by the output name": "SELECT r.cuisine AS kind, count(*) AS n FROM orders o INNER JOIN restaurants r ON o.restaurant_id = r.restaurant_id GROUP BY kind",
    "the dimension first, inner": "SELECT r.cuisine, sum(o.total) AS t FROM restaurants r JOIN orders o ON r.restaurant_id = o.restaurant_id GROUP BY r.cuisine",
    "inside a WITH step": "WITH t AS (SELECT r.cuisine, sum(o.total) AS s FROM orders o JOIN restaurants r ON o.restaurant_id = r.restaurant_id GROUP BY r.cuisine) "
                          "SELECT cuisine, s FROM t",
}


@pytest.mark.parametrize("sql", KEEPS_UNMATCHED.values(), ids=KEEPS_UNMATCHED.keys())
def test_queries_that_keep_the_unmatched_rows_pass(sql):
    check_joins(sql, TABLES, ORPHANS)


@pytest.mark.parametrize("sql", DROPS_UNMATCHED.values(), ids=DROPS_UNMATCHED.keys())
def test_an_inner_join_that_drops_recorded_unmatched_rows_from_a_grouping_is_refused_with_the_fix(sql):
    with pytest.raises(QueryRejected, match="orders rows with no matching restaurants row must stay") as caught:
        check_joins(sql, TABLES, ORPHANS)
    assert "LEFT JOIN restaurants" in str(caught.value)


def test_without_recorded_evidence_the_same_inner_join_passes():
    check_joins(DROPS_UNMATCHED["an inner join grouped by the dimension"], TABLES, JOINS)


def test_the_refused_query_and_its_fix_differ_by_exactly_the_dropped_rows():
    db = duckdb.connect()
    db.execute("CREATE TABLE orders AS SELECT * FROM (VALUES (1, 10, 5.0), (2, 10, 7.0), (3, 99, 4.0), (4, NULL, 1.0)) t(order_id, restaurant_id, total)")
    db.execute("CREATE TABLE restaurants AS SELECT * FROM (VALUES (10, 'thai')) t(restaurant_id, cuisine)")
    dropped = db.execute(DROPS_UNMATCHED["an inner join grouped by the dimension"]).fetchall()
    kept = sorted(db.execute(KEEPS_UNMATCHED["the left join from the fact"]).fetchall(), key=str)
    assert dropped == [("thai", 12.0)] and kept == [("thai", 12.0), (None, 5.0)]


def test_the_evidence_reaches_the_certified_join_and_the_prompt():
    from app.context.registry_context import certified_definitions, certified_joins
    from packages.platform_contracts.semantic import SemanticRegistryDocument

    raw = _contract_with_joins().model_dump(mode="json")
    raw["contract"]["contract_version"] = "v2"  # join evidence is a v2 field
    for join in raw["contract"]["joins"]:
        join["evidence"] = {"from_rows": 100, "from_distinct_keys": 40, "null_key_rows": 3, "orphan_rows": 4, "to_rows": 40, "to_distinct_keys": 40}
    document = SemanticRegistryDocument.model_validate(raw)
    (join,) = certified_joins(document)
    assert (join.join_type, join.unmatched_rows) == ("left", 7)
    assert "7 online_retail_ii rows have no products row" in json.loads(certified_definitions(document))["joins"][0]
