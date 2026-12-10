"""WP-E5: a join with `history` is a range join on the event time (valid_from <= event < valid_to).

The synthetic star schema moves one restaurant to another city on a known date, so sales by city "as of the order date" and by "the city today"
differ. Both are checked against `truth_star.json`, which the generator works out without the product, and again in plain Python here.
"""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import date

import duckdb
import pytest
from reference_stack import join_profile
from reference_stack import synthetic_star_contract as star
from reference_stack.synthetic.config import GeneratorConfig
from reference_stack.synthetic.food_delivery import generate
from tests.analysis_support import ask, parquet_rows, run, star_contract

from app.compiler import CompilationError, DuckDBCompilerAdapter
from app.context.registry_context import certified_joins
from app.execution.duckdb_gateway import DuckDBGateway
from app.execution.gateway import ExecutionLimits
from app.execution.result_validation import run_control_totals, validate_result
from packages.platform_contracts.semantic import SemanticContract, SemanticRegistryDocument

HISTORY_JOIN = "orders_to_restaurant_history"
HISTORY = {"event_field_id": "orders.order_date", "valid_from_field_id": "restaurants_history.valid_from", "valid_to_field_id": "restaurants_history.valid_to"}


@pytest.fixture(scope="module")
def food(tmp_path_factory):
    directory = tmp_path_factory.mktemp("star")
    generate(GeneratorConfig(tier="S"), directory)
    return directory, star.sources(directory)


@pytest.fixture(scope="module")
def truth(food):
    return json.loads((food[0] / "truth_star.json").read_text())


@pytest.fixture(scope="module")
def profile(food):
    return join_profile.profile(star_contract(with_history()), food[1])[HISTORY_JOIN]


def with_history(evidence=None, **changes):
    """The draft with its history join written as a real history join and approved, as the draft's own note asks. Still a draft."""

    def mutate(raw):
        join = next(j for j in raw["joins"] if j["id"] == HISTORY_JOIN)
        join.update(history=dict(HISTORY), approved=True, **changes)
        if evidence is not None:
            join["evidence"] = evidence.model_dump(mode="json")

    return mutate


def cents(rows) -> dict:
    return {city: round(float(value) * 100) for city, value in rows if city is not None}


def test_the_profile_shows_versions_that_do_not_overlap(food, profile):
    versions: dict = defaultdict(list)
    for row in parquet_rows(food[0], "restaurants_history"):
        versions[row["restaurant_id"]].append((row["valid_from"], row["valid_to"]))
    overlaps = sum(a[0] < b[1] and b[0] < a[1] for spans in versions.values() for i, a in enumerate(spans) for b in spans[i + 1 :])
    assert profile.overlapping_versions == overlaps == 0
    assert profile.to_rows > profile.to_distinct_keys  # one restaurant has two versions: keys repeat, which is what history is
    join = next(j for j in star_contract(with_history()).joins if j.id == HISTORY_JOIN)
    assert join_profile.certifiable(join, profile)


def test_sales_by_city_as_of_the_order_date_equal_the_truth_and_differ_from_todays_city(food, truth, profile):
    c = star_contract(with_history(profile))
    compiler = DuckDBCompilerAdapter()
    question = ask(c, "order_value", ["city_at_order_time"])
    gateway = DuckDBGateway(food[1], allowed_root=food[0])
    plan = compiler.compile(question, c)
    result = gateway.execute(plan, limits=ExecutionLimits())
    assert cents(result.rows) == truth["maps"]["order_value_usd_cents_by_city_as_of"]
    assert plan.applied_join_ids == (HISTORY_JOIN,)
    assert '"valid_from" <= d0."order_date" AND d0."order_date" < d1."valid_to"' in plan.sql
    # The runtime's own checks accept it: no order was counted twice or dropped.
    control = run_control_totals(question, c, compile_plan=compiler.compile, gateway=gateway, limits=ExecutionLimits())
    assert validate_result(result, plan, question, c, control_totals=control).acceptable

    # The same money by the city each restaurant is in today (the open-ended version) is a different answer: the moved restaurant's earlier sales go with it.
    today = {r["restaurant_id"]: r["city"] for r in parquet_rows(food[0], "restaurants_history") if r["valid_to"] == date(9999, 12, 31)}
    current: dict = defaultdict(int)
    for o in parquet_rows(food[0], "star_orders"):
        if o["status"] != "cancelled" and o["currency"] == "USD" and o["restaurant_id"] in today:
            current[today[o["restaurant_id"]]] += int(o["total_amount"] * 100)
    assert dict(current) == truth["maps"]["order_value_usd_cents_by_city_current"] != truth["maps"]["order_value_usd_cents_by_city_as_of"]


def test_the_day_of_the_move_belongs_to_the_new_city(food, truth, profile):
    c = star_contract(with_history(profile))
    moved = truth["moved_restaurant"]
    rows = parquet_rows(food[0], "restaurants_history")
    boundary = {r["valid_from"].isoformat() for r in rows if r["restaurant_id"] == moved["restaurant_id"] and r["city"] == moved["new_city"]}
    assert boundary == {moved["moved_on"]}  # the old version ends and the new one starts on this day
    on_the_day = [o for o in parquet_rows(food[0], "star_orders") if o["order_date"].isoformat() == moved["moved_on"]]
    names = {r["restaurant_id"]: {(h["valid_from"], h["valid_to"], h["city"]) for h in rows if h["restaurant_id"] == r["restaurant_id"]} for r in rows}
    expected: dict = defaultdict(int)
    for o in on_the_day:
        city = next((city for lo, hi, city in names.get(o["restaurant_id"], ()) if lo <= o["order_date"] < hi), None)
        expected[city] += 1
    question = ask(c, "order_count", ["city_at_order_time"],
                   time_range={"dimension_id": "order_date", "start": f"{moved['moved_on']}T00:00:00", "end": f"{moved['moved_on']}T00:00:00"})
    _, _, got = run(food, c, question)
    assert dict(got) == dict(expected) and on_the_day


def test_a_history_join_without_a_profile_or_with_overlapping_versions_is_refused(profile):
    question = lambda c: ask(c, "order_value", ["city_at_order_time"])  # noqa: E731
    cases = [
        (star_contract(with_history()), "no profile"),
        (star_contract(with_history(profile.model_copy(update={"overlapping_versions": 1}))), "does not support"),
        (star_contract(with_history(profile.model_copy(update={"overlapping_versions": None}))), "does not support"),
        (star_contract(with_history(profile, cardinality="one_to_one")), "only supported many-to-one"),
    ]
    for c, message in cases:
        with pytest.raises(CompilationError, match=message) as error:
            DuckDBCompilerAdapter().compile(question(c), c)
        assert error.value.code == "unsafe_join"


def test_overlapping_versions_are_counted(tmp_path):
    """Two versions of one restaurant share July; a third starts exactly when the second ends, which is not an overlap."""
    raw = star_contract(with_history()).model_dump(mode="json")
    sources = {}
    con = duckdb.connect()
    versions = "('r1', DATE '2024-01-01', DATE '2024-08-01'), ('r1', DATE '2024-07-01', DATE '2024-10-01'), ('r1', DATE '2024-10-01', DATE '9999-12-31')"
    for name, select in (("star_orders", "SELECT 'r1' AS restaurant_id"),
                         ("restaurants_history", f"SELECT * FROM (VALUES {versions}) v(restaurant_id, valid_from, valid_to)")):
        sources[name] = tmp_path / f"{name}.parquet"
        con.execute(f"COPY ({select}) TO '{sources[name].as_posix()}' (FORMAT PARQUET)")
    raw["joins"] = [j for j in raw["joins"] if j["id"] == HISTORY_JOIN]
    c = SemanticContract.model_validate(raw)
    assert join_profile.profile(c, sources)[HISTORY_JOIN].overlapping_versions == 1


def test_the_standard_path_is_never_offered_a_history_join(profile):
    c = star_contract(with_history(profile))
    document = SemanticRegistryDocument(lifecycle="certified", contract=c)  # in this test only: nothing is certified
    offered = certified_joins(document)
    assert offered and not any(j.right == "restaurants_history" for j in offered)
