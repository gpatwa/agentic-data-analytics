"""The standard path may not group its result by a key column the contract names by a dimension (owner approval `standard_named_key_grouping`,
2026-12-16; finding R08 of the 2026-12-12 live F1 run). SYNTHETIC DATA: the WP-D1 draft contract, set to certified in memory only."""

from __future__ import annotations

import pytest
from reference_stack import synthetic_star_contract as star

from app.context.registry_context import certified_joins, certified_named_keys
from app.execution.gateway import QueryRejected
from app.execution.join_guard import NamedKey, check_named_keys
from packages.platform_contracts.semantic import SemanticRegistryDocument


def _document() -> SemanticRegistryDocument:
    raw = star.build().model_dump(mode="json")
    raw["lifecycle"] = "certified"  # in memory only: the draft on disk stays a draft
    return SemanticRegistryDocument.model_validate(raw)


DOC = _document()
KEYS = certified_named_keys(DOC)
TABLES = {spec[0]: [c.split(":")[0] for c in spec[4].split()] for spec in star.TABLES.values()}


def refused(sql: str) -> str:
    with pytest.raises(QueryRejected) as caught:
        check_named_keys(sql, TABLES, KEYS)
    return str(caught.value)


def allowed(sql: str) -> None:
    check_named_keys(sql, TABLES, KEYS)


def test_the_contract_names_the_lookup_keys_and_nothing_else():
    found = {(k.table, k.column): k.names for k in KEYS}
    assert found[("menu_items", "restaurant_id")] == ("restaurants.restaurant_name",)  # the refused second route (R08)
    assert found[("star_orders", "restaurant_id")] == ("restaurants.restaurant_name",)
    assert found[("star_order_items", "item_id")] == ("menu_items.name",)
    assert found[("cuisines", "cuisine_id")] == ("cuisines.cuisine",)
    tables = {table for table, _ in found}
    assert not {("star_orders", "order_id"), ("star_order_items", "order_id"), ("star_orders", "order_date"), ("calendar", "d")} & set(found)
    assert "customers" not in tables and "couriers" not in tables  # restricted, or nothing names them
    assert not [k for k in found if k[1] in star.RESTRICTED]


def test_r08_grouping_by_the_menus_restaurant_id_is_refused():
    reason = refused("SELECT m.restaurant_id, SUM(i.line_total) AS gross_sales FROM star_order_items i JOIN menu_items m ON i.item_id = m.item_id "
                     "GROUP BY m.restaurant_id")
    assert "menu_items.restaurant_id" in reason and "restaurants.restaurant_name" in reason


def test_p03_grouping_by_the_orders_restaurant_id_is_refused_and_by_the_name_is_allowed():
    refused("SELECT o.restaurant_id, SUM(i.quantity) FROM star_order_items i JOIN star_orders o ON i.order_id = o.order_id GROUP BY o.restaurant_id")
    allowed("SELECT r.restaurant_name, SUM(i.quantity) FROM star_order_items i JOIN star_orders o ON i.order_id = o.order_id "
            "LEFT JOIN restaurants r ON o.restaurant_id = r.restaurant_id GROUP BY r.restaurant_name")


@pytest.mark.parametrize("sql", [
    "SELECT restaurant_id, COUNT(*) FROM star_orders GROUP BY 1",  # a position
    "SELECT restaurant_id AS place, COUNT(*) FROM star_orders GROUP BY place",  # an alias
    "SELECT restaurant_id, COUNT(*) FROM star_orders GROUP BY ALL",
    "SELECT restaurant_id, COUNT(*) FROM star_orders GROUP BY ROLLUP (restaurant_id)",
    "WITH t AS (SELECT restaurant_id AS place, subtotal FROM star_orders) SELECT place, SUM(subtotal) FROM t GROUP BY place",  # renamed in a step
    "SELECT s.place, COUNT(*) FROM (SELECT restaurant_id AS place FROM star_orders) s GROUP BY s.place",  # a subquery
    "SELECT restaurant_id, COUNT(*) FROM star_orders GROUP BY restaurant_id UNION ALL SELECT 'x', 1",  # either side of a UNION
])
def test_every_way_of_naming_the_key_in_the_results_grouping_is_refused(sql):
    assert "star_orders.restaurant_id" in refused(sql)


def test_a_with_step_may_group_by_a_key_when_the_result_groups_by_the_name():
    allowed("WITH per AS (SELECT restaurant_id, COUNT(*) AS n FROM star_orders GROUP BY restaurant_id) "
            "SELECT r.restaurant_name, SUM(per.n) FROM per JOIN restaurants r ON per.restaurant_id = r.restaurant_id GROUP BY r.restaurant_name")


PER = "WITH per AS (SELECT restaurant_id, COUNT(*) AS n FROM star_orders GROUP BY restaurant_id) "


@pytest.mark.parametrize("sql", [
    # P03-2 of the 2026-12-24 live run, as the model wrote it
    "WITH sold AS (SELECT o.restaurant_id, SUM(i.quantity) AS items_sold FROM star_order_items AS i LEFT JOIN star_orders AS o ON i.order_id = o.order_id "
    "WHERE i.order_status <> 'cancelled' GROUP BY o.restaurant_id) SELECT r.restaurant_id AS restaurant_id, r.restaurant_name AS restaurant_name, "
    "COALESCE(s.items_sold, 0) AS items_sold FROM restaurants AS r LEFT JOIN sold AS s ON s.restaurant_id = r.restaurant_id "
    "ORDER BY items_sold DESC, r.restaurant_id",
    PER + "SELECT * FROM per",
    PER + "SELECT r.restaurant_name, per.n FROM per JOIN restaurants r ON per.restaurant_id = r.restaurant_id",  # the key not shown: names can repeat
    PER + ", b AS (SELECT restaurant_id AS place, n FROM per WHERE n > 5) SELECT place, n FROM b",  # through a second step
    PER + "SELECT restaurant_id, n, SUM(n) OVER () AS total FROM per",  # a window total keeps every row
    PER + "SELECT per.restaurant_id, per.n, c.d FROM calendar c CROSS JOIN per",  # calendar does not refer to restaurants
    PER + "SELECT restaurant_id, n FROM per UNION ALL SELECT 'all', SUM(n) FROM per",
    "SELECT s.place, s.n FROM (SELECT restaurant_id AS place, COUNT(*) AS n FROM star_orders GROUP BY 1) s",
])
def test_a_result_that_lists_a_steps_rows_grouped_by_a_key_is_refused(sql):
    reason = refused(sql)
    assert "lists rows" in reason and "star_orders.restaurant_id" in reason and "restaurants.restaurant_name" in reason


def test_listing_items_by_id_with_the_name_beside_it_is_refused():
    assert "menu_items.name" in refused("WITH q AS (SELECT item_id, SUM(quantity) AS n FROM star_order_items GROUP BY item_id) "
                                        "SELECT m.name, q.n FROM q JOIN menu_items m ON q.item_id = m.item_id")


@pytest.mark.parametrize("sql", [
    PER + "SELECT AVG(n) FROM per",  # one row
    PER + "SELECT n, COUNT(*) AS restaurants FROM per GROUP BY n",  # grouped by something else
    PER + "SELECT o.order_id, per.n FROM star_orders o JOIN per ON o.restaurant_id = per.restaurant_id",  # the rows are orders
    PER + ", o AS (SELECT * FROM star_orders) SELECT o.order_id, per.n FROM o JOIN per ON o.restaurant_id = per.restaurant_id",
    PER + "SELECT order_id FROM star_orders WHERE restaurant_id IN (SELECT restaurant_id FROM per WHERE n > 5)",  # only a filter
    "WITH named AS (SELECT r.restaurant_name, COUNT(*) AS n FROM star_orders o LEFT JOIN restaurants r ON o.restaurant_id = r.restaurant_id "
    "GROUP BY r.restaurant_name) SELECT restaurant_name, n FROM named",
    "WITH m AS (SELECT order_date, COUNT(*) AS n FROM star_orders GROUP BY order_date) SELECT order_date, n, LAG(n) OVER (ORDER BY order_date) FROM m",
])
def test_a_step_grouped_by_a_key_may_feed_a_result_that_does_not_list_it(sql):
    allowed(sql)


@pytest.mark.parametrize("sql", [
    "SELECT DISTINCT restaurant_id, SUM(subtotal) OVER (PARTITION BY restaurant_id) AS total FROM star_orders",  # GROUP BY by another name
    "SELECT DISTINCT restaurant_id FROM star_orders",
    "SELECT DISTINCT restaurant_id AS place FROM star_orders",
    "SELECT DISTINCT r.restaurant_name, o.restaurant_id FROM star_orders o LEFT JOIN restaurants r ON o.restaurant_id = r.restaurant_id",
    "SELECT DISTINCT restaurant_id FROM star_orders JOIN restaurants USING (restaurant_id)",
    "WITH d AS (SELECT DISTINCT restaurant_id, SUM(subtotal) OVER (PARTITION BY restaurant_id) AS total FROM star_orders) SELECT * FROM d",
    "WITH d AS (SELECT DISTINCT restaurant_id AS place FROM star_orders), e AS (SELECT place FROM d) SELECT e.place FROM e",
    "WITH d AS (SELECT DISTINCT restaurant_id FROM star_orders) SELECT r.restaurant_id, r.restaurant_name FROM d JOIN restaurants r "
    "ON d.restaurant_id = r.restaurant_id",
    "WITH o AS (SELECT restaurant_id FROM star_orders) SELECT DISTINCT * FROM o",
    "SELECT DISTINCT o.restaurant_id, d.d FROM star_orders o JOIN calendar d ON o.order_date = d.d",
])
def test_distinct_over_a_shown_key_is_refused(sql):
    reason = refused(sql)
    assert "SELECT DISTINCT" in reason and "restaurants.restaurant_name" in reason


@pytest.mark.parametrize("sql", [
    "SELECT DISTINCT r.restaurant_name FROM star_orders o LEFT JOIN restaurants r ON o.restaurant_id = r.restaurant_id",
    "SELECT DISTINCT platform, SUM(subtotal) OVER (PARTITION BY platform) FROM star_orders",
    "SELECT COUNT(DISTINCT restaurant_id) FROM star_orders",
    "WITH d AS (SELECT DISTINCT restaurant_id FROM star_orders) SELECT COUNT(*) FROM d",
    "WITH d AS (SELECT DISTINCT restaurant_id, platform FROM star_orders) SELECT platform, COUNT(*) FROM d GROUP BY platform",
    # a DISTINCT step that only filters
    "WITH d AS (SELECT DISTINCT restaurant_id FROM star_orders WHERE platform = 'app') SELECT r.restaurant_name FROM restaurants r "
    "JOIN d ON d.restaurant_id = r.restaurant_id",
    "WITH d AS (SELECT DISTINCT restaurant_id FROM star_orders WHERE platform = 'app') SELECT o.order_id, o.restaurant_id FROM star_orders o "
    "JOIN d ON d.restaurant_id = o.restaurant_id",
])
def test_distinct_that_does_not_show_a_key_per_row_is_allowed(sql):
    allowed(sql)


def test_unnamed_keys_dates_and_plain_dimensions_are_allowed():
    allowed("SELECT order_id, SUM(quantity) FROM star_order_items GROUP BY order_id")  # orders are measured: a fact, not a lookup
    allowed("SELECT order_date, COUNT(*) FROM star_orders GROUP BY order_date")
    allowed("SELECT platform, COUNT(*) FROM star_orders GROUP BY platform")
    allowed("SELECT COUNT(*) FROM star_orders")
    allowed("SELECT restaurant_id FROM star_orders WHERE platform = 'app'")  # not grouped: not this check's concern


def test_an_identifier_dimension_certifies_grouping_by_the_id():
    raw = DOC.model_dump(mode="json")
    raw["contract"]["dimensions"].append({"id": "restaurant_ref", "dataset_id": "orders", "field_id": "orders.restaurant_id",
                                          "entity_id": "orders_row", "dimension_type": "identifier", "owner_ids": [star.OWNER["id"]]})
    keys = {(k.table, k.column) for k in certified_named_keys(SemanticRegistryDocument.model_validate(raw))}
    assert ("star_orders", "restaurant_id") not in keys and ("menu_items", "restaurant_id") in keys


def test_no_named_keys_checks_nothing_and_a_draft_contract_gives_none():
    check_named_keys("SELECT restaurant_id, COUNT(*) FROM star_orders GROUP BY 1", TABLES, ())
    with pytest.raises(ValueError):
        certified_named_keys(star.build())
    assert NamedKey("t", "c", ("u.n",)) == NamedKey("t", "c", ("u.n",))


def test_the_standard_path_refuses_before_the_query_reaches_the_gateway():
    from app.runtime.standard_answers import StandardAnswerService, TenantData

    class Gateway:
        dialect = "duckdb"
        calls = 0

        def execute(self, *args, **kwargs):
            Gateway.calls += 1

    data = TenantData(gateway=Gateway(), tables=TABLES, joins=certified_joins(DOC), named_keys=KEYS)
    service = StandardAnswerService(lambda _rid: None, lambda _tenant: data)
    with pytest.raises(QueryRejected, match="menu_items.restaurant_id"):
        service._run("SELECT m.restaurant_id, SUM(i.line_total) FROM star_order_items i JOIN menu_items m ON i.item_id = m.item_id GROUP BY 1", data)
    assert Gateway.calls == 0
