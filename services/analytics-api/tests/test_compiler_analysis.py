"""WP-E3: the analysis operators having, top_n_within, share_of_total, running_total and rank, on retail-shaped and synthetic star data.

Every expected number is computed here in plain Python from the rows, never through the product.
"""

from __future__ import annotations

from collections import defaultdict

import pytest
from pydantic import ValidationError
from reference_stack import e2e_online_retail as retail
from reference_stack import synthetic_star_contract as star
from reference_stack.synthetic.config import GeneratorConfig
from reference_stack.synthetic.food_delivery import generate
from tests.analysis_support import (
    ask,
    month,
    parquet_rows,
    retail_contract,
    run,
    sales_rows,
    star_contract,
    totals,
    write_retail,
)

from app.compiler import CompilationError
from app.compiler.adapter import (
    DatabricksCompilerAdapter,
    DuckDBCompilerAdapter,
    PostgreSQLCompilerAdapter,
    SnowflakeCompilerAdapter,
)
from app.execution.validation import validate_read_only_sql

SALES = sales_rows()
BY_PAIR = totals(SALES, lambda r: (r["country"], r["product"]))
BY_COUNTRY = totals(SALES, lambda r: r["country"])


@pytest.fixture(scope="module")
def shop(tmp_path_factory):
    directory = tmp_path_factory.mktemp("retail")
    return directory, write_retail(directory)


@pytest.fixture(scope="module")
def food(tmp_path_factory):
    directory = tmp_path_factory.mktemp("star")
    generate(GeneratorConfig(tier="S"), directory)
    return directory, star.sources(directory)


@pytest.fixture(scope="module")
def sold(food):
    """The synthetic order lines the `gross_sales` metric counts (not cancelled, US dollars), each with its cuisine and dish."""
    directory = food[0]
    items = {m["item_id"]: m for m in parquet_rows(directory, "menu_items")}
    categories = {c["category_id"]: c for c in parquet_rows(directory, "categories")}
    cuisines = {c["cuisine_id"]: c["cuisine"] for c in parquet_rows(directory, "cuisines")}
    out = []
    for line in parquet_rows(directory, "star_order_items"):
        if line["order_status"] != "cancelled" and line["currency"] == "USD":
            item = items[line["item_id"]]
            out.append({"cuisine": cuisines[categories[item["category_id"]]["cuisine_id"]], "dish": item["name"], "amount": line["line_total"]})
    return out


@pytest.fixture(scope="module")
def usd_orders(food):
    return [o for o in parquet_rows(food[0], "star_orders") if o["status"] != "cancelled" and o["currency"] == "USD"]


def ranks(values: dict, descending: bool = True) -> dict:
    """RANK in plain Python: 1 plus the number of strictly better values."""
    return {key: 1 + sum((other > value) if descending else (other < value) for other in values.values()) for key, value in values.items()}


# ---- having ------------------------------------------------------------------------------------------------------------------------------------------


def test_having_keeps_only_the_groups_whose_total_passes(shop):
    c = retail_contract()
    _, columns, rows = run(shop, c, ask(c, "sales_amount", ["country"], analysis={"operator": "having", "metric_id": "sales_amount", "comparison": "greater_than", "value": 100}))
    assert columns == ("dimension_0", "metric_0")
    assert dict(rows) == {k: v for k, v in BY_COUNTRY.items() if v > 100} and len(rows) < len(BY_COUNTRY)


@pytest.mark.parametrize("comparison, passes", [("equals", lambda v: v == 120), ("not_equals", lambda v: v != 120), ("greater_than_or_equal", lambda v: v >= 120),
                                                ("less_than", lambda v: v < 120), ("less_than_or_equal", lambda v: v <= 120)])
def test_every_comparison_including_the_boundary(shop, comparison, passes):
    c = retail_contract()
    assert BY_COUNTRY["France"] == 120
    _, _, rows = run(shop, c, ask(c, "sales_amount", ["country"], analysis={"operator": "having", "metric_id": "sales_amount", "comparison": comparison, "value": 120}))
    assert dict(rows) == {k: v for k, v in BY_COUNTRY.items() if passes(v)}


def test_having_that_nothing_passes_is_an_empty_answer(shop):
    c = retail_contract()
    _, _, rows = run(shop, c, ask(c, "sales_amount", ["country"], analysis={"operator": "having", "metric_id": "sales_amount", "comparison": "greater_than", "value": 10**9}))
    assert rows == []


def test_having_on_synthetic_restaurants_through_a_join(food, usd_orders):
    c = star_contract()
    names = {r["restaurant_id"]: r["restaurant_name"] for r in parquet_rows(food[0], "restaurants")}
    value = totals(usd_orders, lambda o: names.get(o["restaurant_id"]), "total_amount")
    cut = sorted(value.values())[len(value) // 2]
    plan, _, rows = run(food, c, ask(c, "order_value", ["restaurant_name"], analysis={"operator": "having", "metric_id": "order_value", "comparison": "greater_than", "value": float(cut)}))
    assert {k: v for k, v in rows} == {k: v if v != int(v) else int(v) for k, v in value.items() if v > cut}
    assert plan.applied_join_ids == ("orders_to_restaurants",)


# ---- rank and top_n_within ---------------------------------------------------------------------------------------------------------------------------


def test_rank_within_a_country_gives_ties_the_same_place(shop):
    c = retail_contract()
    _, columns, rows = run(shop, c, ask(c, "sales_amount", ["country", "product"], analysis={"operator": "rank", "metric_id": "sales_amount", "partition_dimension_id": "country"}))
    assert columns == ("dimension_0", "dimension_1", "metric_0", "analysis_0")
    expected = {}
    for country in BY_COUNTRY:
        inside = {product: v for (k, product), v in BY_PAIR.items() if k == country}
        expected.update({(country, product): place for product, place in ranks(inside).items()})
    assert {(r[0], r[1]): r[3] for r in rows} == expected
    assert expected[("United Kingdom", "Widget")] == expected[("United Kingdom", "Gadget")] == 1 and expected[("United Kingdom", "Doodad")] == 3


def test_rank_over_everything_lowest_first(shop):
    c = retail_contract()
    _, _, rows = run(shop, c, ask(c, "sales_amount", ["country"], analysis={"operator": "rank", "metric_id": "sales_amount", "direction": "asc"}))
    assert {r[0]: r[2] for r in rows} == ranks(BY_COUNTRY, descending=False)
    assert [r[2] for r in rows] == sorted(r[2] for r in rows)  # in rank order when the intent asks for no sort


def test_top_one_per_country_keeps_both_sides_of_a_tie(shop):
    c = retail_contract()
    _, _, rows = run(shop, c, ask(c, "sales_amount", ["country", "product"], analysis={"operator": "top_n_within", "metric_id": "sales_amount", "partition_dimension_id": "country", "n": 1}))
    best = {country: max(v for (k, _), v in BY_PAIR.items() if k == country) for country in BY_COUNTRY}
    assert {(r[0], r[1]): r[2] for r in rows} == {key: v for key, v in BY_PAIR.items() if v == best[key[0]]}
    assert sum(r[0] == "United Kingdom" for r in rows) == 2


def test_top_n_per_cuisine_on_synthetic_data_through_three_joins(food, sold):
    c = star_contract()
    pair = totals(sold, lambda r: (r["cuisine"], r["dish"]))
    plan, _, rows = run(food, c, ask(c, "gross_sales", ["cuisine", "item_name"], analysis={"operator": "top_n_within", "metric_id": "gross_sales", "partition_dimension_id": "cuisine", "n": 2}))
    expected = {}
    for cuisine in {k for k, _ in pair}:
        inside = {dish: v for (k, dish), v in pair.items() if k == cuisine}
        expected.update({(cuisine, dish): inside[dish] for dish, place in ranks(inside).items() if place <= 2})
    assert {(r[0], r[1]): float(r[2]) for r in rows} == {k: float(v) for k, v in expected.items()}
    assert plan.applied_join_ids == ("categories_to_cuisines", "items_to_menu_items", "menu_items_to_categories")


def test_the_intent_sort_and_limit_apply_after_the_window(shop):
    c = retail_contract()
    question = ask(c, "sales_amount", ["country"], analysis={"operator": "rank", "metric_id": "sales_amount"},
                   sort=[{"target_kind": "metric", "target_id": "sales_amount", "direction": "asc"}], limit=1)
    _, _, rows = run(shop, c, question)
    smallest = min(BY_COUNTRY, key=BY_COUNTRY.get)
    assert rows == [(smallest, BY_COUNTRY[smallest], len(BY_COUNTRY))]  # still ranked among all three


# ---- share_of_total ----------------------------------------------------------------------------------------------------------------------------------


def test_share_of_everything_adds_up_to_one(shop):
    c = retail_contract()
    _, _, rows = run(shop, c, ask(c, "sales_amount", ["country"], analysis={"operator": "share_of_total", "metric_id": "sales_amount"}))
    total = sum(BY_COUNTRY.values())
    assert {r[0]: r[2] for r in rows} == pytest.approx({k: v / total for k, v in BY_COUNTRY.items()})
    assert sum(r[2] for r in rows) == pytest.approx(1)


def test_share_within_a_country_and_a_group_that_totals_zero_has_no_share(shop):
    c = retail_contract()
    months = totals(SALES, lambda r: (month(r["day"]), r["country"]))
    whole = totals(SALES, lambda r: month(r["day"]))
    _, _, rows = run(shop, c, ask(c, "sales_amount", ["invoice_date", "country"], analysis={"operator": "share_of_total", "metric_id": "sales_amount", "partition_dimension_id": "invoice_date"}))
    assert {(r[0][:7], r[1]): r[3] for r in rows} == pytest.approx({k: v / whole[k[0]] for k, v in months.items()})
    # Germany's January and February sales are zero: within Germany those months have a total of zero only when grouped alone
    germany = ask(c, "sales_amount", ["country", "product"], filters=[{"field_id": "lines.country", "operator": "equals", "values": ["Germany"]}],
                  time_range={"dimension_id": "invoice_date", "end": "2011-03-01T00:00:00"},
                  analysis={"operator": "share_of_total", "metric_id": "sales_amount", "partition_dimension_id": "country"})
    _, _, rows = run(shop, c, germany)
    assert len(rows) == 2 and all(r[2] == 0 and r[3] is None for r in rows)


def test_share_of_orders_by_platform_within_country_on_synthetic_data(food):
    c = star_contract()
    orders = parquet_rows(food[0], "star_orders")
    pair = totals(orders, lambda o: (o["country"], o["platform"]), None)
    country = totals(orders, lambda o: o["country"], None)
    _, _, rows = run(food, c, ask(c, "order_count", ["country", "platform"], analysis={"operator": "share_of_total", "metric_id": "order_count", "partition_dimension_id": "country"}))
    assert {(r[0], r[1]): r[3] for r in rows} == pytest.approx({k: v / country[k[0]] for k, v in pair.items()})


# ---- running_total -----------------------------------------------------------------------------------------------------------------------------------


def running(values: dict) -> dict:
    """{(group, period): value} -> the same keys with values added up along period inside each group."""
    out, so_far = {}, defaultdict(int)
    for group, period in sorted(values):
        so_far[group] += values[(group, period)]
        out[(group, period)] = so_far[group]
    return out


def test_running_total_by_month_restarts_for_each_country_and_counts_repeated_lines_once_per_month(shop):
    c = retail_contract()
    _, _, rows = run(shop, c, ask(c, "sales_amount", ["country", "invoice_date"], analysis={"operator": "running_total", "metric_id": "sales_amount", "order_dimension_id": "invoice_date"}))
    monthly = totals(SALES, lambda r: (r["country"], month(r["day"])))
    assert {(r[0], r[1][:7]): r[3] for r in rows} == running(monthly)
    assert len(rows) == len(monthly)  # one row per country and recorded month; the empty March is not invented
    assert running(monthly)[("United Kingdom", "2011-04")] == BY_COUNTRY["United Kingdom"]


def test_running_total_of_synthetic_orders_over_the_year(food, usd_orders):
    c = star_contract()
    _, _, rows = run(food, c, ask(c, "order_value", ["order_date"], analysis={"operator": "running_total", "metric_id": "order_value", "order_dimension_id": "order_date"}))
    monthly = totals(usd_orders, lambda o: month(o["order_date"]), "total_amount")
    expected = running({("all", k): v for k, v in monthly.items()})
    assert [(r[0][:7], float(r[2])) for r in rows] == [(k, float(expected[("all", k)])) for k in sorted(monthly)]


# ---- what is refused ---------------------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "by, analysis, message",
    [
        (["country"], {"operator": "pivot", "metric_id": "sales_amount"}, "operator"),
        (["country"], {"operator": "having", "metric_id": "sales_amount", "comparison": "greater_than"}, "having needs: value"),
        (["country"], {"operator": "having", "metric_id": "sales_amount", "comparison": "like", "value": 1}, "comparison"),
        (["country"], {"operator": "having", "metric_id": "sales_amount", "comparison": "greater_than", "value": float("nan")}, "finite"),
        (["country"], {"operator": "having", "metric_id": "sales_amount", "comparison": "greater_than", "value": 1, "n": 3}, "does not take: n"),
        (["country"], {"operator": "having", "metric_id": "units_sold", "comparison": "greater_than", "value": 1}, "not selected"),
        ([], {"operator": "having", "metric_id": "sales_amount", "comparison": "greater_than", "value": 1}, "at least one grouping"),
        (["country", "product"], {"operator": "top_n_within", "metric_id": "sales_amount", "n": 3}, "needs: partition_dimension_id"),
        (["country", "product"], {"operator": "top_n_within", "metric_id": "sales_amount", "partition_dimension_id": "country", "n": 0}, "greater than or equal to 1"),
        (["country"], {"operator": "top_n_within", "metric_id": "sales_amount", "partition_dimension_id": "country", "n": 3}, "second grouping"),
        (["country", "product"], {"operator": "share_of_total", "metric_id": "sales_amount", "partition_dimension_id": "invoice_date"}, "not one of the intent's groupings"),
        (["country"], {"operator": "running_total", "metric_id": "sales_amount"}, "needs: order_dimension_id"),
        (["country"], {"operator": "rank"}, "needs: metric_id"),
        (["country"], {"operator": "rank", "metric_id": "sales_amount", "sql": "DROP TABLE x"}, "Extra inputs"),
    ],
)
def test_a_badly_shaped_analysis_is_refused_by_the_intent(by, analysis, message):
    with pytest.raises(ValidationError, match=message):
        ask(retail_contract(), "sales_amount", by, analysis=analysis)


def test_a_running_total_needs_something_with_an_order():
    c = retail_contract()
    question = ask(c, "sales_amount", ["country"], analysis={"operator": "running_total", "metric_id": "sales_amount", "order_dimension_id": "country"})
    with pytest.raises(ValueError, match="temporal or numeric"):
        DuckDBCompilerAdapter().compile(question, c)


@pytest.mark.parametrize("metric", ["distinct_invoices", "average_invoice_value"])
@pytest.mark.parametrize("operator", ["share_of_total", "running_total"])
def test_only_a_sum_or_a_count_is_added_across_groups(metric, operator):
    c = retail_contract()
    extra = {"order_dimension_id": "invoice_date"} if operator == "running_total" else {}
    with pytest.raises(CompilationError, match="sum or a count") as error:
        DuckDBCompilerAdapter().compile(ask(c, metric, ["invoice_date"], analysis={"operator": operator, "metric_id": metric, **extra}), c)
    assert error.value.code == "analysis_unsupported"


def test_a_restricted_field_is_still_refused_as_a_partition():
    def customer(raw):
        raw["dimensions"].append({"id": "customer", "dataset_id": "lines", "field_id": "lines.customer_id", "dimension_type": "categorical", "owner_ids": ["team.semantic-owners"]})

    c = retail_contract(customer)
    question = ask(c, "sales_amount", ["customer", "country"], analysis={"operator": "top_n_within", "metric_id": "sales_amount", "partition_dimension_id": "customer", "n": 1})
    with pytest.raises(CompilationError) as error:
        DuckDBCompilerAdapter().compile(question, c)
    assert error.value.code == "restricted_field"


def test_with_a_minimum_group_size_a_share_is_refused_and_a_rank_sees_only_the_groups_large_enough(shop):
    c = retail_contract()
    compiler = DuckDBCompilerAdapter(min_cohort=4)
    with pytest.raises(CompilationError, match="minimum group size"):
        compiler.compile(ask(c, "sales_amount", ["country"], analysis={"operator": "share_of_total", "metric_id": "sales_amount"}), c)
    _, _, rows = run(shop, c, ask(c, "sales_amount", ["country"], analysis={"operator": "rank", "metric_id": "sales_amount"}), compiler)
    large = {k: v for k, v in BY_COUNTRY.items() if sum(r["country"] == k for r in SALES) >= 4}
    assert {r[0]: r[1] for r in rows} == large and len(large) < len(BY_COUNTRY)


@pytest.mark.parametrize("adapter, dialect", [(DuckDBCompilerAdapter(), "duckdb"), (SnowflakeCompilerAdapter(), "snowflake"),
                                              (DatabricksCompilerAdapter(), "databricks"), (PostgreSQLCompilerAdapter(), "postgres")])
def test_every_operator_is_deterministic_and_passes_the_read_only_validator(adapter, dialect):
    c = retail_contract()
    shapes = [
        {"operator": "having", "metric_id": "sales_amount", "comparison": "greater_than", "value": 1},
        {"operator": "top_n_within", "metric_id": "sales_amount", "partition_dimension_id": "country", "n": 3},
        {"operator": "share_of_total", "metric_id": "sales_amount", "partition_dimension_id": "country"},
        {"operator": "running_total", "metric_id": "sales_amount", "order_dimension_id": "invoice_date"},
        {"operator": "rank", "metric_id": "sales_amount"},
    ]
    for analysis in shapes:
        question = ask(c, "sales_amount", ["country", "invoice_date"], analysis=analysis)
        plan = adapter.compile(question, c)
        validate_read_only_sql(plan.sql, dialect=dialect, allowed_tables=[retail.TABLE], case_sensitive_quoted=dialect == "postgres")
        assert plan == adapter.compile(question, c) and plan.applied_filter_ids == ("sales_lines",)


# ---- the intent, the prompt and the served path ------------------------------------------------------------------------------------------------------


def test_an_intent_without_analysis_serialises_as_before():
    c = retail_contract()
    assert "analysis" not in ask(c, "sales_amount").model_dump(mode="json")
    with_one = ask(c, "sales_amount", ["country"], analysis={"operator": "rank", "metric_id": "sales_amount"}).model_dump(mode="json")
    assert with_one["analysis"] == {"operator": "rank", "metric_id": "sales_amount"}


def test_the_model_is_told_about_the_operators():
    from app.runtime.intent_node import INTENT_PROMPT_VERSION, _prompt
    from packages.platform_contracts.context_snapshot import ContextPack

    context = ContextPack(snapshot_id="s", tenant_id="tenant-a", query="q", token_budget=2_000, estimated_tokens=1, items=())
    prompt = _prompt("top products per country", context, "run-1", "{}")
    assert INTENT_PROMPT_VERSION != "v1"
    assert all(name in prompt for name in ("having", "top_n_within", "share_of_total", "running_total", "rank", "analysis"))


def test_the_served_path_answers_an_analysis_only_confirmed_checked_and_said(tmp_path):
    """Until WP-E6 the served path refused any analysis, so that none was answered with part of it unchecked or unsaid. That property is kept:
    the question does not name the grouping, so the person is asked first and the question names the operator; the answer carries the
    operator's result check in its validation report and the operator in plain words in its evidence."""
    from reference_stack import e2e_duckdb as e

    write_retail(tmp_path)
    ds = retail.build(tmp_path, 2)
    reply = {"dataset_id": "lines", "metrics": [{"metric_id": "sales_amount"}], "semantic_contract": {"contract_id": "online-retail-ii", "contract_version": "fixture-2"},
             "group_by": [{"dimension_id": "country"}], "analysis": {"operator": "rank", "metric_id": "sales_amount"}}
    case = next(c for c in ds.cases if c.id == "R01")
    env = e.Env(ds, tmp_path / "work", {"R01": reply}, cost_cap=1e9, s6=True)
    asked = env.ask(case)
    assert asked["state"] == "waiting_clarification"
    assert "then calculated as each country ranked by sales amount, highest first, overall" in asked["outcome"]["questions"][0]["prompt"]

    env = e.Env(ds, tmp_path / "work2", {"R01": reply}, cost_cap=1e9, confirm="habitual")
    body = env.ask(case)
    outcome = body["outcome"]
    assert outcome["outcome"] == "answer" and outcome["certified"] is True, outcome
    assert env.asked == 1  # answered only after the person said yes to the reading that names the operator
    assert outcome["evidence"]["analysis"] == "each country ranked by sales amount, highest first, overall (ties share a rank)"
    assert outcome["evidence"]["analysis_check"].startswith("each rank is one plus the number of groups")
    report = env.runtime.reports.get("tenant-a", body["run_id"])
    assert report.status == "valid" and "analysis:rank" in report.checks
    assert [row[:3] for row in outcome["result"]["rows"]] == [["United Kingdom", "290", 1], ["France", "120", 2], ["Germany", "25", 3]]
