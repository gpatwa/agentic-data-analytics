"""WP-A1 (G2): when a model query is refused or does not run, the reason goes back to the model, at most twice. A timeout, a cost-limit
refusal, a restricted-column refusal and the model's own "cannot answer" are never retried. Answer keys are plain Python."""

from __future__ import annotations

import json
from decimal import Decimal
from types import SimpleNamespace

import duckdb
import pytest

from app.execution.duckdb_gateway import DuckDBGateway
from app.execution.gateway import CostLimitExceeded, ExecutionCancelled, ExecutionTimeout
from app.execution.join_guard import CertifiedJoin
from app.runtime.standard_answers import PROMPT_VERSION, StandardAnswerService, TenantData, describe_parquet

ORDERS = [(1, "France", Decimal("10.00"), "c1"), (2, "Germany", Decimal("25.50"), "c2"), (3, "France", Decimal("4.50"), "c1")]
ITEMS = [(1, 2), (1, 1), (2, 5), (3, 1), (3, 1), (3, 4)]
TOTAL = sum(total for _, _, total, _ in ORDERS)  # the independent key
QUESTION = "What is the total of all orders?"

GOOD = "SELECT sum(total) AS total FROM orders"
FAN_OUT = "SELECT sum(o.total) AS total FROM orders o JOIN items i ON o.order_id = i.order_id"
NO_SUCH_COLUMN = "SELECT sum(amount) AS total FROM orders"


@pytest.fixture(scope="module")
def tenant(tmp_path_factory) -> TenantData:
    folder = tmp_path_factory.mktemp("retry")
    con = duckdb.connect()
    con.execute("CREATE TABLE orders (order_id INTEGER, country VARCHAR, total DECIMAL(10,2), customer_id VARCHAR)")
    con.executemany("INSERT INTO orders VALUES (?, ?, ?, ?)", ORDERS)
    con.execute("CREATE TABLE items (order_id INTEGER, qty INTEGER)")
    con.executemany("INSERT INTO items VALUES (?, ?)", ITEMS)
    sources = {}
    for name in ("orders", "items"):
        sources[name] = folder / f"{name}.parquet"
        con.execute(f"COPY {name} TO '{sources[name].as_posix()}' (FORMAT PARQUET)")
    restricted = frozenset({"customer_id"})
    return TenantData(
        gateway=DuckDBGateway(sources, allowed_root=folder, hidden_columns=restricted, isolated=True),
        tables=describe_parquet(sources), restricted_columns=restricted,
        joins=(CertifiedJoin("items", ("order_id",), "orders", ("order_id",), "many_to_one"),),
    )


class Scripted:
    """A model that returns the next reply of a script, and keeps every prompt. A string is a query; an exception is raised."""

    def __init__(self, *replies) -> None:
        self.replies, self.prompts = list(replies), []

    def complete_json(self, *, prompt, schema, max_tokens):
        self.prompts.append(prompt)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return {"sql": reply, "reading": "scripted"} if isinstance(reply, str) else reply


def run(tenant: TenantData, model: Scripted):
    service = StandardAnswerService(lambda _rid: model, lambda _t: tenant)
    return service._make(SimpleNamespace(request_text=QUESTION, request_id="tester:1"), tenant)


def test_a_refused_query_is_corrected_on_the_second_attempt(tenant):
    model = Scripted(FAN_OUT, GOOD)
    record = run(tenant, model)
    assert record.status == "answered" and record.sql == GOOD and record.result.rows[0][0] == TOTAL
    assert [a["outcome"] for a in record.attempts] == ["rejected", "answered"] and len(model.prompts) == 2
    assert record.attempts[0]["sql"] == FAN_OUT and "would count each orders row" in record.attempts[0]["reason"]
    assert record.attempts[1] == {"sql": GOOD, "outcome": "answered", "reason": ""}


def test_three_refused_queries_end_as_rejected(tenant):
    model = Scripted(FAN_OUT, FAN_OUT, FAN_OUT, GOOD)  # a fourth reply exists and must never be asked for
    record = run(tenant, model)
    assert record.status == "rejected" and record.result is None and "would count each orders row" in record.reason
    assert [a["outcome"] for a in record.attempts] == ["rejected"] * 3 and len(model.prompts) == 3


def test_the_second_prompt_holds_the_reason_and_the_previous_query_and_keeps_the_question_last(tenant):
    model = Scripted(FAN_OUT, GOOD)
    record = run(tenant, model)
    first, second = model.prompts
    assert "Your previous query was refused" not in first
    assert f"Your previous query was refused: {record.attempts[0]['reason']}. Write a corrected query." in second
    assert f"Previous query: {json.dumps(FAN_OUT)}" in second
    assert second.splitlines()[-1] == f"Request: {json.dumps(QUESTION)}" == first.splitlines()[-1]
    assert PROMPT_VERSION == "standard-sql-v5" == record.prompt_version


def test_a_query_the_engine_cannot_run_is_retried_without_the_engines_message(tenant):
    model = Scripted(NO_SUCH_COLUMN, GOOD)
    record = run(tenant, model)
    assert record.status == "answered" and [a["outcome"] for a in record.attempts] == ["failed", "answered"]
    assert "BinderException" in model.prompts[1] and "Candidate bindings" not in model.prompts[1]  # the error's type, never its text


@pytest.mark.parametrize("sql", [
    "SELECT customer_id, sum(total) AS total FROM orders GROUP BY customer_id",
    "SELECT * FROM orders WHERE customer_id = 'c1'",  # refused for the star, but it names a restricted column: still no retry
    "SELECT count(*) AS n FROM orders a JOIN orders b USING (customer_id)",  # names it where the column check does not look
    "SELECT t['customer_id'] AS c FROM orders t",
])
def test_a_query_that_names_a_restricted_column_is_never_retried(tenant, sql):
    model = Scripted(sql, GOOD)
    record = run(tenant, model)
    assert record.status in ("rejected", "failed") and record.result is None and len(model.prompts) == 1 and len(record.attempts) == 1


class Raising:
    """The tenant's gateway, except that every query ends in the given error."""

    dialect, isolated, hidden_columns = "duckdb", True, frozenset({"customer_id"})

    def __init__(self, error: Exception) -> None:
        self.error = error

    def execute(self, plan, *, limits):
        raise self.error


@pytest.mark.parametrize("error", [ExecutionTimeout("query exceeded the execution timeout"), CostLimitExceeded("estimated cost exceeds the execution limit"),
                                   ExecutionCancelled("query was cancelled")])
def test_a_timeout_a_cost_refusal_and_a_cancel_are_never_retried(tenant, error):
    from dataclasses import replace

    model = Scripted(GOOD, GOOD)
    record = run(replace(tenant, gateway=Raising(error)), model)
    assert record.status == "failed" and type(error).__name__ in record.reason and len(model.prompts) == 1 and len(record.attempts) == 1


def test_cannot_answer_is_never_retried(tenant):
    model = Scripted({"cannot_answer": True, "reason": "no weather data"}, GOOD)
    record = run(tenant, model)
    assert record.status == "cannot_answer" and record.reason == "no weather data" and len(model.prompts) == 1
    assert record.attempts == ({"sql": None, "outcome": "cannot_answer", "reason": "no weather data"},)


def test_the_model_may_give_up_after_a_refusal(tenant):
    record = run(tenant, Scripted(FAN_OUT, {"cannot_answer": True, "reason": "cannot do it"}))
    assert record.status == "cannot_answer" and [a["outcome"] for a in record.attempts] == ["rejected", "cannot_answer"]


def test_a_model_failure_on_a_retry_keeps_what_was_tried(tenant):
    record = run(tenant, Scripted(FAN_OUT, RuntimeError("boom")))
    assert record.status == "failed" and record.reason == "the model did not reply" and [a["outcome"] for a in record.attempts] == ["rejected"]


def test_a_corrected_answer_says_so_in_the_response(tenant):
    from datetime import datetime, timezone

    from app.runtime.analyze_service import _standard

    record = run(tenant, Scripted(FAN_OUT, GOOD))
    base = {"query_id": "q", "tenant_id": "t", "user_id": "u", "dataset": "orders", "generated_at": datetime.now(timezone.utc)}
    outcome = _standard(base, None, record)
    assert outcome.certified is False and outcome.evidence.generated_sql == GOOD
    (note,) = [a for a in outcome.assumptions if a.startswith("Attempt 1")]
    assert "would count each orders row" in note
    assert len(_standard(base, None, run(tenant, Scripted(GOOD))).assumptions) == 1  # a first-time answer carries no extra note
