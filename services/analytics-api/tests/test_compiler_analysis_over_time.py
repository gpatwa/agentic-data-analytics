"""WP-E4: change_vs_previous, compare_snapshots, consecutive_periods, state_transition and the weighted_percentile aggregation.

Every expected value is computed here in plain Python from the rows, never through the product. The edge cases are in the data on purpose: a first
period, a previous value of zero, a month with nothing in it, several events in one period, an entity listed twice and a group with no weight.
"""

from __future__ import annotations

import math
from datetime import date, datetime, timedelta

import duckdb
import pytest
from pydantic import ValidationError
from reference_stack import synthetic_star_contract as star
from reference_stack.synthetic.config import GeneratorConfig
from reference_stack.synthetic.food_delivery import generate
from tests.analysis_support import (
    ask,
    parquet_rows,
    retail_contract,
    run,
    sales_rows,
    star_contract,
    totals,
    write_retail,
)

from app.compiler import CompilationError, DuckDBCompilerAdapter
from app.compiler.adapter import DatabricksCompilerAdapter, PostgreSQLCompilerAdapter, SnowflakeCompilerAdapter
from app.context.registry_context import certified_vocabulary
from app.execution.duckdb_gateway import DuckDBGateway
from app.execution.gateway import ExecutionLimits
from app.execution.result_validation import run_control_totals, validate_result
from app.execution.validation import validate_read_only_sql
from packages.platform_contracts.semantic import SemanticContract, SemanticRegistryDocument

SALES = sales_rows()


@pytest.fixture(scope="module")
def shop(tmp_path_factory):
    directory = tmp_path_factory.mktemp("retail")
    return directory, write_retail(directory)


@pytest.fixture(scope="module")
def food(tmp_path_factory):
    directory = tmp_path_factory.mktemp("star")
    generate(GeneratorConfig(tier="S"), directory)
    return directory, star.sources(directory)


def with_rule(previous="calendar_period", on_zero="null", metric="sales_amount"):
    def mutate(raw):
        raw["contract_version"] = "v2"
        next(m for m in raw["metrics"] if m["id"] == metric)["change_rule"] = {"previous": previous, "on_zero": on_zero}

    return mutate


# ---- change_vs_previous ------------------------------------------------------------------------------------------------------------------------------


def start_of(day: date, grain: str) -> date:
    day = day.date() if isinstance(day, datetime) else day
    if grain == "day":
        return day
    if grain == "week":
        return day - timedelta(days=day.weekday())
    if grain == "month":
        return day.replace(day=1)
    if grain == "quarter":
        return date(day.year, 3 * ((day.month - 1) // 3) + 1, 1)
    return date(day.year, 1, 1)


def period_before(start: date, grain: str) -> date:
    return start_of(start - timedelta(days=1), grain)


def changes(values: dict, grain: str, previous_rule: str) -> dict:
    """{(group, period start): value} -> {(group, period): (value, previous, change, percent change)}."""
    out = {}
    for group in {g for g, _ in values}:
        periods = sorted(p for g, p in values if g == group)
        for index, period in enumerate(periods):
            before = periods[index - 1] if index else None
            if previous_rule == "calendar_period" and before != period_before(period, grain):
                before = None
            now, was = values[(group, period)], None if before is None else values[(group, before)]
            change = None if was is None else now - was
            percent = None if was in (None, 0) else change / was
            out[(group, period.isoformat())] = (now, was, change, percent)
    return out


def check_changes(rows, expected):
    got = {(r[0], r[1]): r[2:6] for r in rows}
    assert set(got) == set(expected)
    for key, (now, was, change, percent) in expected.items():
        assert got[key][:3] == (now, was, change), key
        assert got[key][3] == (None if percent is None else pytest.approx(float(percent))), key


@pytest.mark.parametrize("previous_rule", ["calendar_period", "recorded_period"])
def test_change_by_month_with_a_first_period_a_missing_month_and_a_previous_value_of_zero(shop, previous_rule):
    c = retail_contract(with_rule(previous_rule))
    question = ask(c, "sales_amount", ["country", "invoice_date"], analysis={"operator": "change_vs_previous", "metric_id": "sales_amount", "order_dimension_id": "invoice_date"})
    _, columns, rows = run(shop, c, question)
    assert columns == ("dimension_0", "dimension_1", "metric_0", "analysis_0", "analysis_1", "analysis_2")
    expected = changes(totals(SALES, lambda r: (r["country"], start_of(r["day"], "month"))), "month", previous_rule)
    check_changes(rows, expected)
    assert expected[("Germany", "2011-01-01")][1] is None  # the first period has nothing before it
    assert expected[("Germany", "2011-02-01")][1:] == (0, 0, None)  # from zero there is no percent change
    april = expected[("France", "2011-04-01")]  # March has no rows: the two rules part here
    assert april[1] == (None if previous_rule == "calendar_period" else 20)


def test_the_not_applicable_rule_tells_a_zero_previous_value_apart_from_no_previous_value(shop):
    c = retail_contract(with_rule("recorded_period", "not_applicable"))
    question = ask(c, "sales_amount", ["country", "invoice_date"], analysis={"operator": "change_vs_previous", "metric_id": "sales_amount", "order_dimension_id": "invoice_date"})
    _, columns, rows = run(shop, c, question)
    assert columns[-1] == "analysis_3"
    expected = changes(totals(SALES, lambda r: (r["country"], start_of(r["day"], "month"))), "month", "recorded_period")
    assert {(r[0], r[1]): r[6] for r in rows} == {k: "n/a" if v[1] == 0 else None for k, v in expected.items()}
    assert [k for k, v in expected.items() if v[1] == 0]


@pytest.mark.parametrize("grain", ["day", "week", "month", "quarter", "year"])
def test_the_calendar_rule_finds_the_period_before_at_every_grain(food, grain):
    c = star_contract(with_rule("calendar_period", metric="order_count"))
    orders = parquet_rows(food[0], "star_orders")
    question = ask(c, "order_count", [{"dimension_id": "order_date", "time_granularity": grain}],
                   analysis={"operator": "change_vs_previous", "metric_id": "order_count", "order_dimension_id": "order_date"})
    _, _, rows = run(food, c, question)
    expected = changes(totals(orders, lambda o: ("all", start_of(o["order_date"], grain)), None), grain, "calendar_period")
    assert {("all", r[0]): r[2] for r in rows} == {k: v[1] for k, v in expected.items()}
    if grain != "year":
        assert sum(v[1] is not None for v in expected.values()) > 0  # something really was matched with the period before


def test_a_metric_with_no_certified_change_rule_is_refused():
    c = retail_contract()
    question = ask(c, "sales_amount", ["invoice_date"], analysis={"operator": "change_vs_previous", "metric_id": "sales_amount", "order_dimension_id": "invoice_date"})
    with pytest.raises(CompilationError, match="no certified rule") as error:
        DuckDBCompilerAdapter().compile(question, c)
    assert error.value.code == "analysis_unsupported"


# ---- compare_snapshots -------------------------------------------------------------------------------------------------------------------------------


def snapshots(first: dict, second: dict) -> dict:
    out = {}
    for key in set(first) | set(second):
        a, b = first.get(key), second.get(key)
        status = "added" if key not in first else "removed" if key not in second else "unchanged" if a == b else "changed"
        out[key] = (a, b, None if a is None or b is None else b - a, status)
    return out


def compare(c, by, first, second, **extra):
    return ask(c, "sales_amount", by, analysis={"operator": "compare_snapshots", "metric_id": "sales_amount", "order_dimension_id": "invoice_date",
                                                 "first_period": first, "second_period": second}, **extra)


def in_month(number, key):
    return totals([r for r in SALES if r["day"].month == number], key)


def test_two_months_side_by_side_with_what_was_added_removed_changed_and_unchanged(shop):
    c = retail_contract()
    key = lambda r: (r["country"], r["product"])  # noqa: E731
    _, columns, rows = run(shop, c, compare(c, ["country", "product", "invoice_date"], "2011-01-15T00:00:00", "2011-02-01T00:00:00"))
    assert columns == ("dimension_0", "dimension_1", "analysis_0", "analysis_1", "analysis_2", "analysis_3")
    expected = snapshots(in_month(1, key), in_month(2, key))
    assert {(r[0], r[1]): r[2:] for r in rows} == expected
    statuses = {v[3] for v in expected.values()}
    _, _, rows = run(shop, c, compare(c, ["country", "invoice_date"], "2011-01-15T00:00:00", "2011-02-01T00:00:00"))
    by_country = snapshots(in_month(1, lambda r: r["country"]), in_month(2, lambda r: r["country"]))
    assert {r[0]: r[1:] for r in rows} == by_country
    assert by_country["Germany"] == (0, 0, 0, "unchanged")
    assert statuses | {v[3] for v in by_country.values()} == {"added", "removed", "changed", "unchanged"}


def test_two_snapshots_of_one_total_including_a_month_with_nothing(shop):
    c = retail_contract()
    _, _, rows = run(shop, c, compare(c, ["invoice_date"], "2011-01-01T00:00:00", "2011-04-30T00:00:00"))
    first, second = sum(in_month(1, lambda r: 1).values()), sum(in_month(4, lambda r: 1).values())
    assert rows == [(first, second, second - first, "changed")]
    _, _, rows = run(shop, c, compare(c, ["invoice_date"], "2011-03-01T00:00:00", "2011-04-01T00:00:00"))
    assert rows == [(None, second, None, "added")]
    _, _, rows = run(shop, c, compare(c, ["invoice_date"], "2009-01-01T00:00:00", "2009-02-01T00:00:00"))
    assert rows == [(None, None, None, "in_neither")]


def test_a_snapshot_comparison_cannot_be_sorted_by_a_column_it_does_not_return():
    c = retail_contract()
    question = compare(c, ["country", "invoice_date"], "2011-01-01T00:00:00", "2011-02-01T00:00:00",
                       sort=[{"target_kind": "metric", "target_id": "sales_amount", "direction": "desc"}])
    with pytest.raises(CompilationError, match="cannot be sorted"):
        DuckDBCompilerAdapter().compile(question, c)


# ---- consecutive_periods -----------------------------------------------------------------------------------------------------------------------------


def runs(events, grain: str, minimum: int) -> set:
    """events: (entity, day). Every run of `minimum` or more periods in a row, as (entity, first period, last period, length)."""
    periods: dict = {}
    for entity, day in events:
        periods.setdefault(entity, set()).add(start_of(day, grain))
    out = set()
    for entity, seen in periods.items():
        for first in seen:
            if period_before(first, grain) in seen:
                continue  # not the start of a run
            last, length = first, 1
            while True:
                after = next((p for p in seen if p > last and period_before(p, grain) == last), None)
                if after is None:
                    break
                last, length = after, length + 1
            if length >= minimum:
                out.add((entity, first.isoformat(), last.isoformat(), length))
    return out


def streak(c, entity, grain, minimum, metric="sales_amount", time="invoice_date"):
    return ask(c, metric, [entity, {"dimension_id": time, "time_granularity": grain}],
               analysis={"operator": "consecutive_periods", "entity_dimension_id": entity, "order_dimension_id": time, "min_run": minimum})


def test_streaks_of_months_stop_at_a_gap(shop):
    c = retail_contract()
    _, columns, rows = run(shop, c, streak(c, "product", "month", 2))
    assert columns == ("dimension_0", "analysis_0", "analysis_1", "analysis_2")
    expected = runs([(r["product"], r["day"]) for r in SALES], "month", 2)
    assert set(rows) == expected and len(rows) == len(expected)
    assert ("Gadget", "2011-01-01", "2011-02-01", 2) in expected  # and April starts a new run after the empty March
    assert not any(row[0] == "Widget" for row in expected)  # several Widget sales in one month are still one month


@pytest.mark.parametrize("grain, minimum", [("day", 3), ("week", 4)])
def test_streaks_on_synthetic_orders_with_many_events_in_a_period(food, grain, minimum):
    c = star_contract()
    names = {r["restaurant_id"]: r["restaurant_name"] for r in parquet_rows(food[0], "restaurants")}
    events = [(names[o["restaurant_id"]], o["order_date"]) for o in parquet_rows(food[0], "star_orders") if o["restaurant_id"] in names]
    question = streak(c, "restaurant_name", grain, minimum, "order_count", "order_date")
    _, _, rows = run(food, c, question.model_copy(update={"limit": 1000}))
    expected = runs(events, grain, minimum)
    assert 0 < len(expected) <= 1000 and set(rows) == expected and len(rows) == len(expected)
    assert len(events) > len({(e, start_of(d, grain)) for e, d in events})  # there really were repeats to remove


# ---- state_transition --------------------------------------------------------------------------------------------------------------------------------

BEFORE = [  # (account, status the day before)
    ("a1", "existing"), ("a2", "existing"), ("a3", "churned"), ("a4", "churned"), ("a5", "new"), ("a6", "resurrected"),
    ("a7", "existing"), ("a7", "existing"),  # listed twice, the same state
    ("a8", "existing"), ("a8", "churned"),  # listed twice, two states
    ("a9", "paused"),  # a state the mapping does not know
    ("a10", None),
]
PAYMENTS = [("a1", 5), ("a1", 7), ("a1", 7), ("a3", 2), ("a5", 1), ("a7", 3), ("a8", 4), ("b1", 9), ("b1", 1), ("b2", 6), (None, 8), ("b3", 0)]
RULES = [
    (None, True, "new"), ("new", True, "existing"), ("existing", True, "existing"), ("churned", True, "resurrected"), ("resurrected", True, "existing"),
    ("new", False, "churned"), ("existing", False, "churned"), ("churned", False, "churned"), ("resurrected", False, "churned"),
]


def accounts_contract(mutate=None) -> dict:
    owner = ["team"]
    datasets = [{"id": t, "display_name": t, "source_asset_id": t, "physical_name": t, "description": t, "owner_ids": owner} for t in ("accounts", "payments")]
    fields = [{"id": f"{t}.{n}", "dataset_id": t, "physical_name": n, "data_type": k} for t, n, k in
              (("accounts", "account", "string"), ("accounts", "status", "string"), ("payments", "account", "string"), ("payments", "amount", "integer"))]
    raw = {
        "contract_version": "v2", "id": "ads", "tenant_id": "tenant-a", "domain": "ads", "version": "draft-1",
        "owners": [{"id": "team", "display_name": "Team", "owner_type": "team"}], "datasets": datasets, "fields": fields,
        "metrics": [{"id": "paying_accounts", "dataset_id": "payments", "aggregation": "count_distinct", "measure_field_id": "payments.account",
                     "grain": {"kind": "row", "key_field_ids": ["payments.amount"]}, "certification": "certified", "owner_ids": owner}],
        "filters": [{"id": "real_payment", "dataset_id": "payments", "field_id": "payments.amount", "operator": "greater_than", "value_source": "literal", "literal_value": 0}],
        "state_transitions": [{"id": "account_status", "previous_entity_field_id": "accounts.account", "previous_state_field_id": "accounts.status",
                               "event_entity_field_id": "payments.account", "owner_ids": owner,
                               "transitions": [{"from_state": a, "active": b, "to_state": c} for a, b, c in RULES]}],
    }
    raw["metrics"][0]["required_filter_ids"] = ["real_payment"]
    if mutate:
        mutate(raw)
    return raw


@pytest.fixture(scope="module")
def ads(tmp_path_factory):
    directory = tmp_path_factory.mktemp("ads")
    con = duckdb.connect()
    sources = {}
    for name, columns, rows in (("accounts", "account VARCHAR, status VARCHAR", BEFORE), ("payments", "account VARCHAR, amount INTEGER", PAYMENTS)):
        con.execute(f"CREATE TABLE {name} ({columns})")
        con.executemany(f"INSERT INTO {name} VALUES (?, ?)", rows)
        sources[name] = directory / f"{name}.parquet"
        con.execute(f"COPY {name} TO '{sources[name].as_posix()}' (FORMAT PARQUET)")
    return directory, sources


def transition(c, **extra):
    return ask(c, "paying_accounts", analysis={"operator": "state_transition", "transition_id": "account_status"}, **extra)


def expected_transitions(paid: set) -> dict:
    states: dict = {}
    for account, status in BEFORE:
        states.setdefault(account, set()).add(status)
    rules = {(a, b): c for a, b, c in RULES}
    out: dict = {}
    for account in set(states) | paid:
        seen = states.get(account)
        was = None if seen is None else "conflicting states" if len(seen - {None}) > 1 else next(iter(seen - {None}), "no state")
        key = (was, rules.get((was, account in paid)))
        out[key] = out.get(key, 0) + 1
    return out


def test_accounts_move_between_states_by_the_certified_mapping(ads):
    c = SemanticContract.model_validate(accounts_contract())
    plan, columns, rows = run(ads, c, transition(c))
    assert columns == ("analysis_0", "analysis_1", "analysis_2") and plan.applied_filter_ids == ("real_payment",)
    paid = {a for a, amount in PAYMENTS if a and amount > 0}
    expected = expected_transitions(paid)
    assert {(r[0], r[1]): r[2] for r in rows} == expected
    assert expected[(None, "new")] == 2  # b1 (paid twice) and b2; b3's payment of zero is filtered out
    assert expected[("existing", "existing")] == 2 and expected[("existing", "churned")] == 1
    assert expected[("conflicting states", None)] == 1 and expected[("paused", None)] == 1 and expected[("no state", None)] == 1  # reported, not guessed


def test_the_filters_of_the_question_say_which_events_count(ads):
    c = SemanticContract.model_validate(accounts_contract())
    _, _, rows = run(ads, c, transition(c, filters=[{"field_id": "payments.amount", "operator": "greater_than", "values": [4]}]))
    assert {(r[0], r[1]): r[2] for r in rows} == expected_transitions({a for a, amount in PAYMENTS if a and amount > 4})


def test_state_transition_refusals():
    def restricted(raw):
        raw["fields"][2]["classification"] = "restricted"

    def policy_on_states(raw):
        raw["policies"] = [{"id": "p", "target_ids": ["accounts"], "classification": "confidential", "allowed_purposes": ["analytics"], "owner_ids": ["team"]}]

    for mutate, code in ((restricted, "restricted_field"), (policy_on_states, "policy_on_joined_data")):
        c = SemanticContract.model_validate(accounts_contract(mutate))
        with pytest.raises(CompilationError) as error:
            DuckDBCompilerAdapter().compile(transition(c), c)
        assert error.value.code == code
    c = SemanticContract.model_validate(accounts_contract())
    with pytest.raises(CompilationError, match="minimum group size"):
        DuckDBCompilerAdapter(min_cohort=5).compile(transition(c), c)
    unknown = ask(c, "paying_accounts", analysis={"operator": "state_transition", "transition_id": "other"})
    with pytest.raises(ValueError, match="unknown state transition"):
        DuckDBCompilerAdapter().compile(unknown, c)


def test_the_vocabulary_lists_the_transitions_only_when_there_are_any():
    with_them = SemanticRegistryDocument.model_validate({"lifecycle": "certified", "contract": accounts_contract()})
    assert '"transition_id":"account_status"' in certified_vocabulary(with_them)
    without = SemanticRegistryDocument.model_validate({"lifecycle": "certified", "contract": accounts_contract(lambda raw: raw.pop("state_transitions"))})
    assert "state_transitions" not in certified_vocabulary(without)
    assert "state_transitions" not in without.model_dump(mode="json")["contract"]  # an empty list is not written, so old contracts hash as before


# ---- weighted_percentile -----------------------------------------------------------------------------------------------------------------------------

FREQUENCY = [  # (region, searches, users): each row stands for `users` people who made that many searches
    ("north", 1, 2), ("north", 2, 2), ("north", 3, 3), ("north", 4, 1),  # median 2.5: it falls between two values
    ("south", 5, 1),
    ("east", 2, 4), ("east", 2, 1), ("east", 9, 5),  # a tie in value, across two rows
    ("west", 7, 0), ("west", 8, None),  # no weight at all: the region has no percentile
    ("north", None, 100),
]


def percentile(pairs, p: float):
    """The percentile of the values written out weight times each, interpolated like a median."""
    expanded = sorted(v for v, w in pairs if v is not None and w and w > 0 for _ in range(w))
    if not expanded:
        return None
    position = p * (len(expanded) - 1)
    low, high = expanded[math.floor(position)], expanded[math.ceil(position)]
    return low + (position - math.floor(position)) * (high - low)


def searches_contract(p: float, version="v2") -> SemanticContract:
    owner = ["team"]
    return SemanticContract.model_validate({
        "contract_version": version, "id": "search", "tenant_id": "tenant-a", "domain": "search", "version": "draft-1",
        "owners": [{"id": "team", "display_name": "Team", "owner_type": "team"}],
        "datasets": [{"id": "freq", "display_name": "freq", "source_asset_id": "freq", "physical_name": "freq", "description": "freq", "owner_ids": owner}],
        "fields": [{"id": f"freq.{n}", "dataset_id": "freq", "physical_name": n, "data_type": k} for n, k in (("region", "string"), ("searches", "integer"), ("users", "integer"))],
        "dimensions": [{"id": "region", "dataset_id": "freq", "field_id": "freq.region", "dimension_type": "categorical", "owner_ids": owner}],
        "metrics": [{"id": "searches_percentile", "dataset_id": "freq", "aggregation": "weighted_percentile", "measure_field_id": "freq.searches",
                     "weighted_percentile": {"weight_field_id": "freq.users", "p": p}, "grain": {"kind": "row", "key_field_ids": ["freq.searches"]},
                     "certification": "certified", "owner_ids": owner}],
    })


@pytest.fixture(scope="module")
def searches(tmp_path_factory):
    directory = tmp_path_factory.mktemp("search")
    con = duckdb.connect()
    con.execute("CREATE TABLE freq (region VARCHAR, searches INTEGER, users INTEGER)")
    con.executemany("INSERT INTO freq VALUES (?, ?, ?)", FREQUENCY)
    path = directory / "freq.parquet"
    con.execute(f"COPY freq TO '{path.as_posix()}' (FORMAT PARQUET)")
    return directory, {"freq": path}


@pytest.mark.parametrize("p", [0, 0.25, 0.5, 0.9, 1])
def test_a_weighted_percentile_equals_the_percentile_of_the_rows_written_out(searches, p):
    c = searches_contract(p)
    _, _, rows = run(searches, c, ask(c, "searches_percentile", ["region"]))
    expected = {region: percentile([(v, w) for r, v, w in FREQUENCY if r == region], p) for region in ("north", "south", "east")}
    assert {r[0]: float(r[1]) for r in rows} == pytest.approx(expected)  # west has no weight, so it is not a group
    _, _, rows = run(searches, c, ask(c, "searches_percentile"))
    assert float(rows[0][0]) == pytest.approx(percentile([(v, w) for _, v, w in FREQUENCY], p))


def test_the_median_from_a_frequency_table_and_an_empty_selection(searches):
    c = searches_contract(0.5)
    north = [{"field_id": "freq.region", "operator": "equals", "values": ["north"]}]
    assert run(searches, c, ask(c, "searches_percentile", filters=north))[2] == [(2.5,)]
    nowhere = [{"field_id": "freq.region", "operator": "equals", "values": ["nowhere"]}]
    assert run(searches, c, ask(c, "searches_percentile", filters=nowhere))[2] == [(None,)]


def test_a_weighted_percentile_passes_the_runtime_result_checks(searches):
    c, compiler = searches_contract(0.5), DuckDBCompilerAdapter()
    question = ask(c, "searches_percentile", ["region"])
    gateway = DuckDBGateway(searches[1], allowed_root=searches[0])
    plan = compiler.compile(question, c)
    result = gateway.execute(plan, limits=ExecutionLimits())
    control = run_control_totals(question, c, compile_plan=compiler.compile, gateway=gateway, limits=ExecutionLimits())
    report = validate_result(result, plan, question, c, control_totals=control)
    assert report.acceptable
    assert "weighted_percentile:finite" in report.checks  # WP-E6: only finiteness can be checked from the result (analysis_checks.WEIGHTED_PERCENTILE_CHECK)


def test_a_weighted_percentile_through_joins_by_cuisine(food):
    """The middle price of a dish sold, counting each line as many times as its quantity."""

    def add(raw):
        raw["metrics"].append({"id": "median_unit_price", "dataset_id": "order_items", "aggregation": "weighted_percentile", "measure_field_id": "order_items.unit_price_cents",
                               "weighted_percentile": {"weight_field_id": "order_items.quantity", "p": 0.5}, "required_filter_ids": ["line_in_usd"],
                               "grain": {"kind": "item", "key_field_ids": ["order_items.order_id", "order_items.line_no"]}, "owner_ids": ["team.semantic-owners"]})

    c = star_contract(add)
    items = {m["item_id"]: m["category_id"] for m in parquet_rows(food[0], "menu_items")}
    categories = {r["category_id"]: r["cuisine_id"] for r in parquet_rows(food[0], "categories")}
    cuisines = {r["cuisine_id"]: r["cuisine"] for r in parquet_rows(food[0], "cuisines")}
    by_cuisine: dict = {}
    for line in parquet_rows(food[0], "star_order_items"):
        if line["currency"] == "USD":
            by_cuisine.setdefault(cuisines[categories[items[line["item_id"]]]], []).append((line["unit_price_cents"], line["quantity"]))
    plan, _, rows = run(food, c, ask(c, "median_unit_price", ["cuisine"]))
    assert {r[0]: float(r[1]) for r in rows} == pytest.approx({k: percentile(v, 0.5) for k, v in by_cuisine.items()})
    assert len(plan.applied_join_ids) == 3


def test_a_percentile_of_a_restricted_value_is_refused():
    raw = searches_contract(0.5).model_dump(mode="json")
    raw["fields"][1]["classification"] = "restricted"
    c = SemanticContract.model_validate(raw)
    with pytest.raises(CompilationError) as error:
        DuckDBCompilerAdapter().compile(ask(c, "searches_percentile"), c)
    assert error.value.code == "restricted_field"


# ---- bad shapes ---------------------------------------------------------------------------------------------------------------------------------------

PERIODS = {"first_period": "2011-01-01T00:00:00", "second_period": "2011-02-01T00:00:00"}


@pytest.mark.parametrize(
    "by, analysis, message",
    [
        (["country"], {"operator": "change_vs_previous", "metric_id": "sales_amount", "order_dimension_id": "invoice_date"}, "not one of the intent's groupings"),
        ([{"dimension_id": "invoice_date"}], {"operator": "change_vs_previous", "metric_id": "sales_amount", "order_dimension_id": "invoice_date"}, "time granularity"),
        (["invoice_date"], {"operator": "compare_snapshots", "metric_id": "sales_amount", "order_dimension_id": "invoice_date", "first_period": PERIODS["first_period"]}, "needs: second_period"),
        (["invoice_date"], {"operator": "compare_snapshots", "metric_id": "sales_amount", "order_dimension_id": "invoice_date", **PERIODS, "second_period": PERIODS["first_period"]}, "two different periods"),
        (["country", "invoice_date"], {"operator": "consecutive_periods", "entity_dimension_id": "country", "order_dimension_id": "invoice_date", "min_run": 1}, "greater than or equal to 2"),
        (["invoice_date"], {"operator": "consecutive_periods", "entity_dimension_id": "invoice_date", "order_dimension_id": "invoice_date", "min_run": 2}, "apart from the time"),
        (["country"], {"operator": "state_transition", "transition_id": "x"}, "no groupings"),
        (["country"], {"operator": "state_transition"}, "needs: transition_id"),
    ],
)
def test_a_badly_shaped_analysis_is_refused_by_the_intent(by, analysis, message):
    with pytest.raises(ValidationError, match=message):
        ask(retail_contract(), "sales_amount", by, analysis=analysis)


def test_periods_are_only_compared_over_a_time_dimension():
    c = retail_contract()
    question = ask(c, "sales_amount", ["country", {"dimension_id": "product", "time_granularity": "month"}],
                   analysis={"operator": "consecutive_periods", "entity_dimension_id": "country", "order_dimension_id": "product", "min_run": 2})
    with pytest.raises(ValueError, match="temporal dimension"):
        DuckDBCompilerAdapter().compile(question, c)


@pytest.mark.parametrize("added", ["change_rule", "weighted_percentile", "state_transitions"])
def test_the_new_contract_fields_need_format_v2(added):
    raw = accounts_contract()
    raw["contract_version"] = "v1"
    metric = raw["metrics"][0]
    if added != "state_transitions":
        del raw["state_transitions"]
    if added == "change_rule":
        metric["change_rule"] = {"previous": "calendar_period", "on_zero": "null"}
    if added == "weighted_percentile":
        metric.update(aggregation="weighted_percentile", measure_field_id="payments.amount", weighted_percentile={"weight_field_id": "payments.amount", "p": 0.5})
    with pytest.raises(ValidationError, match="contract_version v2"):
        SemanticContract.model_validate(raw)


@pytest.mark.parametrize(
    "change, message",
    [
        (lambda m: m.update(weighted_percentile=None), "go together"),
        (lambda m: m["weighted_percentile"].update(p=1.5), "less than or equal to 1"),
        (lambda m: m["weighted_percentile"].update(weight_field_id="freq.region"), "integer field"),
        (lambda m: m.update(measure_field_id="freq.region"), "numeric field"),
    ],
)
def test_a_badly_defined_percentile_is_refused_by_the_contract(change, message):
    raw = searches_contract(0.5).model_dump(mode="json")
    change(raw["metrics"][0])
    with pytest.raises(ValidationError, match=message):
        SemanticContract.model_validate(raw)


def test_a_state_mapping_answers_each_case_once():
    def twice(raw):
        raw["state_transitions"][0]["transitions"].append({"from_state": "new", "active": True, "to_state": "other"})

    with pytest.raises(ValidationError, match="once"):
        SemanticContract.model_validate(accounts_contract(twice))


@pytest.mark.parametrize("adapter, dialect", [(DuckDBCompilerAdapter(), "duckdb"), (SnowflakeCompilerAdapter(), "snowflake"),
                                              (DatabricksCompilerAdapter(), "databricks"), (PostgreSQLCompilerAdapter(), "postgres")])
def test_every_operator_is_deterministic_and_passes_the_read_only_validator(adapter, dialect):
    retail = retail_contract(with_rule())
    accounts, frequency = SemanticContract.model_validate(accounts_contract()), searches_contract(0.5)
    questions = [
        (retail, ask(retail, "sales_amount", ["country", "invoice_date"], analysis={"operator": "change_vs_previous", "metric_id": "sales_amount", "order_dimension_id": "invoice_date"})),
        (retail, compare(retail, ["country", "invoice_date"], **{"first": PERIODS["first_period"], "second": PERIODS["second_period"]})),
        (retail, streak(retail, "country", "month", 2)),
        (accounts, transition(accounts)),
        (frequency, ask(frequency, "searches_percentile", ["region"])),
    ]
    for c, question in questions:
        plan = adapter.compile(question, c)
        validate_read_only_sql(plan.sql, dialect=dialect, allowed_tables=[d.physical_name for d in c.datasets], case_sensitive_quoted=dialect == "postgres")
        assert plan == adapter.compile(question, c)
