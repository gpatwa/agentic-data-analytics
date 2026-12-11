"""WP-E6: each analysis operator's result check passes the real result and blocks a deliberately wrong one.

The real result is compiled and run on DuckDB from the retail fixture (`tests/analysis_support.py`); each wrong result changes one thing an operator
promises, and `validate_result` must call it invalid with that operator's code. A failed check stops the answer as any blocking result check does,
which the last test shows end to end.
"""

from __future__ import annotations

import dataclasses
from decimal import Decimal

import duckdb
import pytest
from reference_stack import e2e_duckdb as e
from reference_stack import e2e_online_retail as retail
from tests.analysis_support import ask, retail_contract, write_retail
from tests.test_compiler_analysis_over_time import BEFORE, PAYMENTS, accounts_contract

from app.compiler import DuckDBCompilerAdapter
from app.execution.analysis_checks import OPERATOR_CHECKS, analysis_columns
from app.execution.duckdb_gateway import DuckDBGateway
from app.execution.gateway import ExecutionLimits, ExecutionResult
from app.execution.result_validation import control_intent, run_control_totals, validate_result
from packages.platform_contracts.semantic import SemanticContract

MONTH = {"dimension_id": "invoice_date", "time_granularity": "month"}


def with_change_rule(raw):
    raw["contract_version"] = "v2"
    next(m for m in raw["metrics"] if m["id"] == "sales_amount")["change_rule"] = {"previous": "recorded_period", "on_zero": "not_applicable"}


CONTRACT = retail_contract(with_change_rule)

QUESTIONS = {
    "having": (["country"], {"operator": "having", "metric_id": "sales_amount", "comparison": "greater_than", "value": 100}),
    "rank": (["country"], {"operator": "rank", "metric_id": "sales_amount"}),
    "top_n_within": (["country", "product"], {"operator": "top_n_within", "metric_id": "sales_amount", "partition_dimension_id": "country", "n": 1}),
    "share_of_total": (["country", "product"], {"operator": "share_of_total", "metric_id": "sales_amount", "partition_dimension_id": "country"}),
    "running_total": (["country", MONTH], {"operator": "running_total", "metric_id": "sales_amount", "order_dimension_id": "invoice_date"}),
    "change_vs_previous": (["country", MONTH], {"operator": "change_vs_previous", "metric_id": "sales_amount", "order_dimension_id": "invoice_date"}),
    "compare_snapshots": (["country", MONTH], {"operator": "compare_snapshots", "metric_id": "sales_amount", "order_dimension_id": "invoice_date",
                                               "first_period": "2011-01-01T00:00:00", "second_period": "2011-04-01T00:00:00"}),
    "consecutive_periods": (["country", MONTH], {"operator": "consecutive_periods", "entity_dimension_id": "country", "order_dimension_id": "invoice_date", "min_run": 2}),
}


@pytest.fixture(scope="module")
def shop(tmp_path_factory):
    directory = tmp_path_factory.mktemp("retail")
    return directory, write_retail(directory)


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


def served(data, contract, intent):
    """The plan, the real result and the control totals, as the certified path gets them."""
    gateway = DuckDBGateway(data[1], allowed_root=data[0])
    compiler = DuckDBCompilerAdapter()
    plan = compiler.compile(intent, contract)
    result = gateway.execute(plan, limits=ExecutionLimits(max_rows=10_000))
    totals = run_control_totals(intent, contract, compile_plan=compiler.compile, gateway=gateway, limits=ExecutionLimits()) if intent.group_by else {}
    return plan, result, totals


def question(operator, **extra):
    by, analysis = QUESTIONS[operator]
    return ask(CONTRACT, "sales_amount", by, analysis=analysis, **extra)


def tamper(result: ExecutionResult, change) -> ExecutionResult:
    rows = [dict(zip(result.columns, row, strict=True)) for row in result.rows]
    change(rows)
    return dataclasses.replace(result, rows=tuple(tuple(r[c] for c in result.columns) for r in rows))


def first(rows, test):
    return next(r for r in rows if test(r))


def _bump_rank(rows):
    top = first(rows, lambda r: r["analysis_0"] == 1)
    top["analysis_0"] = 2


def _swap_shares(rows):
    row = first(rows, lambda r: r["dimension_0"] == "United Kingdom" and r["analysis_0"])
    row["analysis_0"] = row["analysis_0"] * 1.1


def _off_by_one_running_total(rows):
    rows[-1]["analysis_0"] = rows[-1]["analysis_0"] + 1


def _wrong_difference(rows):
    row = first(rows, lambda r: r["analysis_1"] is not None)
    row["analysis_1"] = row["analysis_1"] + 1


def _wrong_previous(rows):
    """A previous value that is self-consistent (difference and percent recomputed) but is not the previous period's value."""
    row = first(rows, lambda r: r["analysis_0"] not in (None, 0))
    row["analysis_0"] = row["analysis_0"] + 5
    row["analysis_1"] = row["metric_0"] - row["analysis_0"]
    row["analysis_2"] = float(row["analysis_1"] / row["analysis_0"])


def _wrong_status(rows):
    row = first(rows, lambda r: r["analysis_3"] == "changed")
    row["analysis_3"] = "unchanged"


def _long_run(rows):
    rows[0]["analysis_2"] = rows[0]["analysis_2"] + 1


WRONG = {
    "having": (lambda rows: rows.append({**rows[0], "dimension_0": "Nowhere", "metric_0": Decimal(50)}), "analysis_having_violated"),
    "rank": (_bump_rank, "analysis_rank_wrong"),
    "top_n_within": (_bump_rank, "analysis_top_n_wrong"),
    "share_of_total": (_swap_shares, "analysis_share_wrong"),
    "running_total": (_off_by_one_running_total, "analysis_running_total_wrong"),
    "change_vs_previous": (_wrong_difference, "analysis_change_wrong"),
    "compare_snapshots": (_wrong_status, "analysis_snapshot_wrong"),
    "consecutive_periods": (_long_run, "analysis_run_wrong"),
}


@pytest.mark.parametrize("operator", list(QUESTIONS))
def test_the_real_result_passes_its_operator_check(shop, operator):
    intent = question(operator)
    plan, result, totals = served(shop, CONTRACT, intent)
    report = validate_result(result, plan, intent, CONTRACT, control_totals=totals)
    assert report.status == "valid", report.issues
    assert f"analysis:{operator}" in report.checks
    assert result.columns == analysis_columns(intent, CONTRACT)


@pytest.mark.parametrize("operator", list(WRONG))
def test_a_deliberately_wrong_result_fails_its_operator_check(shop, operator):
    intent = question(operator)
    plan, result, totals = served(shop, CONTRACT, intent)
    change, code = WRONG[operator]
    report = validate_result(tamper(result, change), plan, intent, CONTRACT, control_totals=totals)
    assert report.status == "invalid" and code in report.blocking_codes, report.issues


def test_a_previous_value_from_the_wrong_period_is_caught_even_when_its_arithmetic_agrees(shop):
    intent = question("change_vs_previous")
    plan, result, totals = served(shop, CONTRACT, intent)
    report = validate_result(tamper(result, _wrong_previous), plan, intent, CONTRACT, control_totals=totals)
    assert report.blocking_codes == ("analysis_change_previous_wrong",), report.issues


def test_n_a_only_beside_a_previous_value_of_zero(shop):
    intent = question("change_vs_previous")
    plan, result, totals = served(shop, CONTRACT, intent)
    assert any(row[-1] == "n/a" for row in result.rows)  # Germany: January sums to zero
    report = validate_result(tamper(result, lambda rows: rows[0].update(analysis_3="n/a") if rows[0]["analysis_0"] != 0 else None), plan, intent, CONTRACT, control_totals=totals)
    assert "analysis_change_wrong" in report.blocking_codes


def test_share_sums_to_one_and_a_zero_partition_has_no_share(shop):
    intent = question("share_of_total")
    plan, result, totals = served(shop, CONTRACT, intent)

    def scale_partition(rows):  # every share of one country off by the same factor: proportions agree, the sum does not
        for row in rows:
            if row["dimension_0"] == "France":
                row["analysis_0"] = row["analysis_0"] * 0.5

    report = validate_result(tamper(result, scale_partition), plan, intent, CONTRACT, control_totals=totals)
    assert "analysis_share_wrong" in report.blocking_codes

    def share_for_zero(rows):  # Germany's sales: 0 + 0 + 25, so give its zero-value group a share in a partition that totals zero
        for row in rows:
            if row["dimension_0"] == "Germany":
                row["metric_0"], row["analysis_0"] = Decimal(0), 0.5

    report = validate_result(tamper(result, share_for_zero), plan, intent, CONTRACT, control_totals=totals)
    assert "analysis_share_wrong" in report.blocking_codes


def test_a_tie_that_does_not_share_a_rank_is_caught(shop):
    intent = ask(CONTRACT, "sales_amount", ["country", "product"], analysis={"operator": "rank", "metric_id": "sales_amount", "partition_dimension_id": "country"})
    plan, result, totals = served(shop, CONTRACT, intent)
    tied = [row for row in result.rows if row[0] == "United Kingdom" and row[2] == 100]
    assert len(tied) == 2 and tied[0][3] == tied[1][3]  # Widget and Gadget tie at 100 in the data

    def split_the_tie(rows):
        first(rows, lambda r: r["dimension_0"] == "United Kingdom" and r["metric_0"] == 100 and r["dimension_1"] == "Gadget")["analysis_0"] = 2

    report = validate_result(tamper(result, split_the_tie), plan, intent, CONTRACT, control_totals=totals)
    assert "analysis_rank_wrong" in report.blocking_codes


def test_runs_that_touch_are_one_run(shop):
    intent = question("consecutive_periods")
    plan, result, totals = served(shop, CONTRACT, intent)

    def split(rows):  # a two-month run written as two touching one-month runs is not a run of two; with a 2-month minimum it fails twice over
        row = rows[0]
        rows.append({**row, "analysis_0": row["analysis_1"], "analysis_2": 1})
        row["analysis_1"], row["analysis_2"] = row["analysis_0"], 1

    report = validate_result(tamper(result, split), plan, intent, CONTRACT, control_totals=totals)
    assert "analysis_run_wrong" in report.blocking_codes


def test_state_transition_check(ads):
    c = SemanticContract.model_validate(accounts_contract())
    intent = ask(c, "paying_accounts", analysis={"operator": "state_transition", "transition_id": "account_status"})
    plan, result, totals = served(ads, c, intent)
    assert validate_result(result, plan, intent, c, control_totals=totals).status == "valid"

    def disallowed(rows):  # an account that was new can become existing or churned, never resurrected
        first(rows, lambda r: r["analysis_0"] == "new")["analysis_1"] = "resurrected"

    for change in (disallowed, lambda rows: rows[0].update(analysis_2=0), lambda rows: rows.append(dict(rows[0]))):
        report = validate_result(tamper(result, change), plan, intent, c, control_totals=totals)
        assert report.status == "invalid", report.issues


def test_a_result_cut_at_the_row_limit_runs_only_the_checks_that_hold_for_part_of_it(shop):
    intent = question("share_of_total", limit=2)
    plan, result, totals = served(shop, CONTRACT, intent)
    assert result.row_count == 2
    report = validate_result(result, plan, intent, CONTRACT, control_totals=totals)
    assert report.acceptable and "analysis_check_partial" in {i.code for i in report.issues}
    assert result.rows[0][0] == result.rows[1][0] == "France"  # ordered by country then product: both rows are France's
    broken = tamper(result, lambda rows: rows[0].update(analysis_0=rows[0]["analysis_0"] * 3))
    assert "analysis_share_wrong" in validate_result(broken, plan, intent, CONTRACT, control_totals=totals).blocking_codes


def test_the_control_query_drops_the_analysis():
    intent = question("top_n_within")
    control = control_intent(intent)
    assert control.analysis is None and control.group_by == [] and control.limit == 1
    assert "analysis" not in control.model_dump(mode="json")


def test_every_operator_has_a_check_and_a_description():
    from app.execution.analysis_checks import _CHECKS
    from packages.platform_contracts.analytics_intent import ANALYSIS_PARAMETERS

    assert set(_CHECKS) == set(OPERATOR_CHECKS)
    assert {name.split(":")[0] for name in _CHECKS} == set(ANALYSIS_PARAMETERS)  # a variant (op:people, WP-G2) is only ever of a real operator
    assert set(_CHECKS) - set(ANALYSIS_PARAMETERS) == {"consecutive_periods:people"}
    assert all("Not checkable" in OPERATOR_CHECKS[o] for o in ("having", "top_n_within", "compare_snapshots", "consecutive_periods", "state_transition",
                                                               "consecutive_periods:people", "cohort_retention"))


def test_a_failed_operator_check_stops_the_answer_end_to_end(tmp_path, monkeypatch):
    """The gateway is made to return a wrong share; the run ends refused as an invalid result, never answered."""

    class WrongShares(DuckDBGateway):
        def execute(self, plan, *, limits):
            result = super().execute(plan, limits=limits)
            if "analysis_0" in result.columns:
                result = tamper(result, lambda rows: rows[0].update(analysis_0=(rows[0]["analysis_0"] or 0) + 0.25))
            return result

    monkeypatch.setattr(e, "DuckDBGateway", WrongShares)
    write_retail(tmp_path)
    raw = retail.contract(3)
    raw["contract"]["contract_version"] = "v2"
    from packages.platform_contracts.semantic import SemanticRegistryDocument

    case = e.Case("W1", "What is each product's share of sales amount within each country?", "answer")
    dataset = dataclasses.replace(retail.build(tmp_path, 3), document=SemanticRegistryDocument.model_validate(raw), cases=(case,))
    by, analysis = QUESTIONS["share_of_total"]
    reply = {"dataset_id": "lines", "semantic_contract": {"contract_id": "online-retail-ii", "contract_version": "fixture-3"}, "metrics": [{"metric_id": "sales_amount"}],
             "group_by": [{"dimension_id": d} for d in by], "analysis": analysis, "limit": 1000}
    env = e.Env(dataset, tmp_path / "work", {"W1": reply}, cost_cap=1e9)
    body = env.ask(case)
    outcome = body["outcome"]
    assert outcome["outcome"] == "failed" and "result" not in outcome, outcome  # as any blocking result check ends a run
    report = env.runtime.reports.get("tenant-a", body["run_id"])
    assert report.status == "invalid" and "analysis_share_wrong" in report.blocking_codes
