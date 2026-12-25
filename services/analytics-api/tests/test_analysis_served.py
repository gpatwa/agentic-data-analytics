"""WP-E6: the analysis operators are served on the certified path, end to end on DuckDB with the local stand-in model.

Each question goes through the governed runtime (`reference_stack/e2e_duckdb.py`): intent node with a recorded reply, resolution, echo and coverage
checks, planning, policy and cost, the compiler, the read-only DuckDB gateway, the result checks (the operator's own included) and the evidence. The
expected rows come from an independent DuckDB statement over the source file, written here by hand and never through the compiler.

The contracts are evaluation fixtures (the harness sets them to certified in a temporary copy only); nothing here certifies a contract.
"""

from __future__ import annotations

import dataclasses
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import duckdb
import pytest
from reference_stack import e2e_duckdb as e
from reference_stack import e2e_online_retail as retail
from tests.analysis_support import write_retail
from tests.test_compiler_analysis_over_time import BEFORE, PAYMENTS, accounts_contract

from packages.platform_contracts.semantic import SemanticRegistryDocument

CONTRACT = {"contract_id": "online-retail-ii", "contract_version": "fixture-3"}
SALES = "NOT is_cancellation"


def retail_document() -> SemanticRegistryDocument:
    """Fixture 3 as a v2 contract with a certified change rule on sales amount (calendar period; n/a on a zero), as WP-E4's tests use it."""
    raw = retail.contract(3)
    raw["contract"]["contract_version"] = "v2"
    next(m for m in raw["contract"]["metrics"] if m["id"] == "sales_amount")["change_rule"] = {"previous": "calendar_period", "on_zero": "not_applicable"}
    return SemanticRegistryDocument.model_validate(raw)


def reply(group_by, analysis, metrics=("sales_amount",), **extra):
    return {"dataset_id": "lines", "semantic_contract": CONTRACT, "metrics": [{"metric_id": m} for m in metrics],
            "group_by": [g if isinstance(g, dict) else {"dimension_id": g} for g in group_by], "analysis": analysis, "limit": 1000, **extra}


MONTH = {"dimension_id": "invoice_date", "time_granularity": "month"}

# id: (question, recorded reply, independent statement over `src`, giving rows in the order of the result's columns)
OPERATORS = {
    "having": (
        "Which countries have sales amount greater than 100?",
        reply(["country"], {"operator": "having", "metric_id": "sales_amount", "comparison": "greater_than", "value": 100}),
        f"SELECT country, SUM(line_amount) FROM src WHERE {SALES} GROUP BY 1 HAVING SUM(line_amount) > 100",
    ),
    "top_n_within": (
        "What is the top 1 product by sales amount in each country?",
        reply(["country", "product"], {"operator": "top_n_within", "metric_id": "sales_amount", "partition_dimension_id": "country", "n": 1}),
        f"""SELECT country, description, s, r FROM (SELECT country, description, SUM(line_amount) AS s,
            RANK() OVER (PARTITION BY country ORDER BY SUM(line_amount) DESC) AS r FROM src WHERE {SALES} GROUP BY 1, 2) WHERE r <= 1""",
    ),
    "share_of_total": (
        "What is each product's share of sales amount within each country?",
        reply(["country", "product"], {"operator": "share_of_total", "metric_id": "sales_amount", "partition_dimension_id": "country"}),
        f"""SELECT country, description, s, CAST(s AS DOUBLE) / NULLIF(SUM(s) OVER (PARTITION BY country), 0) FROM
            (SELECT country, description, SUM(line_amount) AS s FROM src WHERE {SALES} GROUP BY 1, 2)""",
    ),
    "running_total": (
        "What is the running total of sales amount by month?",
        reply([MONTH], {"operator": "running_total", "metric_id": "sales_amount", "order_dimension_id": "invoice_date"}),
        f"""SELECT m, s, SUM(s) OVER (ORDER BY m) FROM (SELECT date_trunc('month', invoice_ts) AS m, SUM(line_amount) AS s
            FROM src WHERE {SALES} GROUP BY 1)""",
    ),
    "rank": (
        "Rank the countries by sales amount",
        reply(["country"], {"operator": "rank", "metric_id": "sales_amount"}),
        f"SELECT country, SUM(line_amount), RANK() OVER (ORDER BY SUM(line_amount) DESC NULLS LAST) FROM src WHERE {SALES} GROUP BY 1",
    ),
    "change_vs_previous": (
        "What is the change in sales amount from the previous month for each country?",
        reply(["country", MONTH], {"operator": "change_vs_previous", "metric_id": "sales_amount", "order_dimension_id": "invoice_date"}),
        f"""SELECT country, m, s, p, s - p, (s - p) / CAST(NULLIF(p, 0) AS DOUBLE), CASE WHEN p = 0 THEN 'n/a' END FROM (
              SELECT country, m, s, CASE WHEN LAG(m) OVER w = m - INTERVAL 1 MONTH THEN LAG(s) OVER w END AS p FROM (
                SELECT country, date_trunc('month', invoice_ts) AS m, SUM(line_amount) AS s FROM src WHERE {SALES} GROUP BY 1, 2)
              WINDOW w AS (PARTITION BY country ORDER BY m))""",
    ),
    "compare_snapshots": (
        "Compare sales amount by country for the months January 2011 and April 2011",
        reply(["country", MONTH], {"operator": "compare_snapshots", "metric_id": "sales_amount", "order_dimension_id": "invoice_date",
                                   "first_period": "2011-01-01T00:00:00", "second_period": "2011-04-01T00:00:00"}),
        f"""WITH t AS (SELECT country, date_trunc('month', invoice_ts) AS m, SUM(line_amount) AS s FROM src WHERE {SALES} GROUP BY 1, 2),
            a AS (SELECT country, s FROM t WHERE m = TIMESTAMP '2011-01-01'), b AS (SELECT country, s FROM t WHERE m = TIMESTAMP '2011-04-01')
            SELECT COALESCE(a.country, b.country), a.s, b.s, b.s - a.s,
                   CASE WHEN a.country IS NULL THEN 'added' WHEN b.country IS NULL THEN 'removed' WHEN a.s = b.s THEN 'unchanged' ELSE 'changed' END
            FROM a FULL OUTER JOIN b ON a.country = b.country""",
    ),
    "consecutive_periods": (
        "Which countries had sales amount in at least 2 consecutive months?",
        reply(["country", MONTH], {"operator": "consecutive_periods", "entity_dimension_id": "country", "order_dimension_id": "invoice_date", "min_run": 2}),
        f"""WITH m AS (SELECT DISTINCT country, date_trunc('month', invoice_ts) AS m FROM src WHERE {SALES}),
            g AS (SELECT country, m, date_diff('month', TIMESTAMP '2000-01-01', m) - ROW_NUMBER() OVER (PARTITION BY country ORDER BY m) AS island FROM m)
            SELECT country, MIN(m), MAX(m), COUNT(*) FROM g GROUP BY country, island HAVING COUNT(*) >= 2""",
    ),
}


def _cell(value):
    """A result cell as both sides are compared: numbers as Decimal rounded to 9 places, timestamps as dates, the rest as text."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, (int, float, Decimal)) and not isinstance(value, bool):
        return round(Decimal(str(value)), 9)
    text = str(value)
    if len(text) >= 10 and text[:4].isdigit() and text[4] == "-":
        return text[:10]
    try:
        return round(Decimal(text), 9)
    except ArithmeticError:
        return text


def _rows(rows) -> list[tuple]:
    return sorted((tuple(_cell(v) for v in row) for row in rows), key=repr)


@pytest.fixture(scope="module")
def shop(tmp_path_factory):
    directory = tmp_path_factory.mktemp("retail")
    sources = write_retail(directory)
    cases = tuple(e.Case(op, question, "answer") for op, (question, _, _) in OPERATORS.items())
    dataset = dataclasses.replace(retail.build(directory, 3), document=retail_document(), cases=cases)
    env = e.Env(dataset, directory / "work", {op: r for op, (_, r, _) in OPERATORS.items()}, cost_cap=1e9)
    return env, dataset, sources[retail.TABLE]


def _independent(parquet: Path, statement: str) -> list[tuple]:
    con = duckdb.connect()
    con.execute(f"CREATE VIEW src AS SELECT * FROM read_parquet('{parquet.as_posix()}')")
    return con.execute(statement).fetchall()


@pytest.mark.parametrize("operator", list(OPERATORS))
def test_each_operator_is_answered_on_the_certified_path_and_matches_an_independent_statement(shop, operator):
    env, dataset, parquet = shop
    body = env.ask(next(c for c in dataset.cases if c.id == operator))
    outcome = body["outcome"]
    assert outcome["outcome"] == "answer", outcome
    assert outcome["certified"] is True
    expected = _independent(parquet, OPERATORS[operator][2])
    assert expected, "the independent statement found nothing, so the comparison would prove nothing"
    assert _rows(outcome["result"]["rows"]) == _rows(expected)
    evidence = outcome["evidence"]
    assert evidence["analysis"] and evidence["analysis_check"]


def test_the_evidence_names_the_operator_and_its_parameters_in_plain_words(shop):
    env, dataset, _ = shop
    words = {}
    for operator in ("top_n_within", "share_of_total", "having", "compare_snapshots"):
        words[operator] = env.ask(next(c for c in dataset.cases if c.id == operator))["outcome"]["evidence"]["analysis"]
    assert words["top_n_within"].startswith("the top 1 product by sales amount within each country")
    assert words["share_of_total"] == "each product's share of the total sales amount within each country"
    assert words["having"] == "keeping only the country groups whose sales amount is more than 100"
    assert "2011-01-01" in words["compare_snapshots"] and "2011-04-01" in words["compare_snapshots"]


def test_the_confirmation_names_the_operator_and_a_yes_is_bound_to_it(tmp_path):
    """A question with a word the reading does not use is put to the person; the prompt says what the operator will calculate. A confirmation given
    for the same reading with a different operator is not accepted."""
    write_retail(tmp_path)
    question = "What is the top 1 product by sales amount in each country, please, as a league table?"
    case = e.Case("T1", question, "answer")
    top = OPERATORS["top_n_within"][1]
    dataset = dataclasses.replace(retail.build(tmp_path, 3), document=retail_document(), cases=(case,))
    env = e.Env(dataset, tmp_path / "work", {"T1": top}, cost_cap=1e9, s6=True)
    body = env.ask(case)
    assert body["state"] == "waiting_clarification", body
    (asked,) = body["outcome"]["questions"]
    assert "then calculated as the top 1 product by sales amount within each country" in asked["prompt"]

    from app.runtime.ontology_node import interpretation_token
    from packages.platform_contracts.analytics_intent import AnalyticalIntent

    def token(analysis):
        return interpretation_token(AnalyticalIntent.model_validate({**top, "analysis": analysis, "query_id": "q", "tenant_id": "tenant-a"}))

    assert asked["choices"][0]["id"] == token(top["analysis"])
    assert token(top["analysis"]) != token({**top["analysis"], "n": 2}) != token(None)
    plain = {k: v for k, v in top.items() if k != "analysis"}
    before = interpretation_token(AnalyticalIntent.model_validate({**plain, "query_id": "q", "tenant_id": "tenant-a"}))
    assert before == token(None)  # an intent without an operator keeps the token it always had


def test_a_coverage_refusal_still_applies_to_an_analysis_question(tmp_path):
    """The operator's words are accounted only for that operator: a share question read as a rank leaves "share" unaccounted and is refused."""
    write_retail(tmp_path)
    case = e.Case("C1", "What is each product's share of sales amount within each country?", "refuse")
    dataset = dataclasses.replace(retail.build(tmp_path, 3), document=retail_document(), cases=(case,))
    wrong = reply(["country", "product"], {"operator": "rank", "metric_id": "sales_amount", "partition_dimension_id": "country"})
    outcome = e.Env(dataset, tmp_path / "work", {"C1": wrong}, cost_cap=1e9).ask(case)["outcome"]
    assert outcome["outcome"] == "refuse", outcome


# ---- state_transition, on its own small contract -----------------------------------------------------------------------------------------------


def test_state_transition_is_answered_and_matches_an_independent_statement(tmp_path):
    con = duckdb.connect()
    sources = {}
    for name, columns, rows in (("accounts", "account VARCHAR, status VARCHAR", BEFORE), ("payments", "account VARCHAR, amount INTEGER", PAYMENTS)):
        con.execute(f"CREATE TABLE {name} ({columns})")
        con.executemany(f"INSERT INTO {name} VALUES (?, ?)", rows)
        sources[name] = tmp_path / f"{name}.parquet"
        con.execute(f"COPY {name} TO '{sources[name].as_posix()}' (FORMAT PARQUET)")
    raw = accounts_contract()
    raw["metrics"][0]["display_name"] = "Paying accounts"
    document = SemanticRegistryDocument.model_validate({"lifecycle": "draft", "contract": raw})
    case = e.Case("S1", "How many paying accounts moved from each state to each state?", "answer")
    intent = {"dataset_id": "payments", "semantic_contract": {"contract_id": "ads", "contract_version": "draft-1"}, "metrics": [{"metric_id": "paying_accounts"}],
              "analysis": {"operator": "state_transition", "transition_id": "account_status"}}
    dataset = e.Dataset("accounts", document, sources, (case,), certified_by_owner=False)
    outcome = e.Env(dataset, tmp_path / "work", {"S1": intent}, cost_cap=1e9).ask(case)["outcome"]
    assert outcome["outcome"] == "answer", (outcome.get("reason_code"), outcome.get("message"))
    rules = ", ".join(f"({'NULL' if a is None else repr(a)}, {str(b).upper()}, {c!r})" for a, b, c in
                      [(None, True, "new"), ("new", True, "existing"), ("existing", True, "existing"), ("churned", True, "resurrected"),
                       ("resurrected", True, "existing"), ("new", False, "churned"), ("existing", False, "churned"), ("churned", False, "churned"),
                       ("resurrected", False, "churned")])
    expected = con.execute(f"""
        WITH b AS (SELECT account, CASE WHEN COUNT(DISTINCT status) > 1 THEN 'conflicting states' ELSE COALESCE(MIN(status), 'no state') END AS s
                   FROM accounts WHERE account IS NOT NULL GROUP BY 1),
             p AS (SELECT DISTINCT account FROM payments WHERE amount > 0 AND account IS NOT NULL),
             r(f, a, t) AS (VALUES {rules})
        SELECT b.s, r.t, COUNT(*) FROM b FULL OUTER JOIN p ON b.account = p.account
        LEFT JOIN r ON r.f IS NOT DISTINCT FROM b.s AND r.a = (p.account IS NOT NULL) GROUP BY 1, 2""").fetchall()
    assert _rows(outcome["result"]["rows"]) == _rows(expected)
    assert outcome["evidence"]["analysis"] == "how many moved from each state to each state, under the certified rule account status"


def test_the_operator_words_are_accounted_only_with_their_operator(tmp_path):
    """Without an analysis the echo and coverage checks are exactly as before for the operator words: "running" is still an unaccounted word for a
    plain monthly total, and a plain sorted reading with "by sales amount" and no sort word is still an unknown grouping. (Since the owner's decision
    of 2026-12-22 a plain sort WITH a top word and a matching sort is the ordering; see `test_a_plain_sort_by_its_own_metric_*` below.)"""
    write_retail(tmp_path)
    plain_sort = {**OPERATORS["top_n_within"][1], "analysis": None, "group_by": [{"dimension_id": "product"}], "limit": 100,
                  "sort": [{"target_kind": "metric", "target_id": "sales_amount", "direction": "desc"}]}
    plain_month = {**OPERATORS["running_total"][1], "analysis": None}
    cases = (e.Case("P1", "What is the product by sales amount?", "refuse"), e.Case("P2", OPERATORS["running_total"][0], "refuse"))
    dataset = dataclasses.replace(retail.build(tmp_path, 3), document=retail_document(), cases=cases)
    env = e.Env(dataset, tmp_path / "work", {"P1": {k: v for k, v in plain_sort.items() if v is not None},
                                              "P2": {k: v for k, v in plain_month.items() if v is not None}}, cost_cap=1e9)
    first, second = (env.ask(c)["outcome"] for c in cases)
    assert first["outcome"] == "refuse" and "unrecognized grouping:sales" in first["explanation"], first  # no sort word, default limit: refused
    assert second["outcome"] == "refuse" and '"running"' in second["explanation"], second


def test_a_plain_sort_by_its_own_metric_is_the_ordering_with_a_top_word(tmp_path):
    """The accepted side of the pair (owner decision 2026-12-22): "top 1 product by sales amount" with one descending sort on sales amount is read as
    the ordering, so the echo check no longer calls "sales amount" an unknown grouping. (This reading names no country grouping, so the question's
    "in each country" is still refused, for that reason and no other.)"""
    write_retail(tmp_path)
    plain_top = {**OPERATORS["top_n_within"][1], "analysis": None, "group_by": [{"dimension_id": "product"}], "limit": 1,
                 "sort": [{"target_kind": "metric", "target_id": "sales_amount", "direction": "desc"}]}
    case = e.Case("P1", OPERATORS["top_n_within"][0], "refuse")
    dataset = dataclasses.replace(retail.build(tmp_path, 3), document=retail_document(), cases=(case,))
    env = e.Env(dataset, tmp_path / "work", {"P1": {k: v for k, v in plain_top.items() if v is not None}}, cost_cap=1e9)
    outcome = env.ask(case)["outcome"]
    assert outcome["outcome"] == "refuse" and "unrecognized grouping" not in outcome["explanation"], outcome
    assert "question groups by:country but intent does not" in outcome["explanation"], outcome
