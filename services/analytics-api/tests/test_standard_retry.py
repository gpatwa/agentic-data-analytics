"""WP-A1 (G2): when a model query is refused for a mistake that can be fixed, the reason goes back to the model, at most twice. A security
refusal, a timeout, a cost-limit refusal and the model's own "cannot answer" are never retried. Answer keys are plain Python."""

from __future__ import annotations

import json
from decimal import Decimal
from types import SimpleNamespace

import duckdb
import pytest

from app.execution.duckdb_gateway import DuckDBGateway
from app.execution.gateway import CostLimitExceeded, ExecutionCancelled, ExecutionError, ExecutionTimeout
from app.execution.join_guard import CertifiedJoin
from app.runtime.standard_answers import PROMPT_VERSION, StandardAnswerService, TenantData, describe_parquet

CANARIES = ("CUSTOMER-CANARY-7731", "CUSTOMER-CANARY-8842")  # stored values of the restricted column: no prompt may ever hold one
ORDERS = [(1, "France", Decimal("10.00"), CANARIES[0]), (2, "Germany", Decimal("25.50"), CANARIES[1]), (3, "France", Decimal("4.50"), CANARIES[0])]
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
    # not read-only
    "DELETE FROM orders",
    "UPDATE orders SET total = 0",
    "CREATE TABLE c AS SELECT total FROM orders",
    "DROP TABLE orders",
    "COPY orders TO '/tmp/out.csv'",
    "SET memory_limit = '100GB'",
    "PRAGMA database_list",
    "ATTACH '/tmp/x.db' AS other",
    "SELECT 1 AS one; DELETE FROM orders",
    # a table that is not allowed
    "SELECT table_name FROM information_schema.tables",
    "SELECT count(*) AS n FROM secrets",
    "SELECT count(*) AS n FROM '/etc/passwd'",
    # a restricted column, named anywhere
    "SELECT customer_id, sum(total) AS total FROM orders GROUP BY customer_id",
    "SELECT * FROM orders WHERE customer_id = 'x'",
    "SELECT count(*) AS n FROM orders a JOIN orders b USING (customer_id)",
    "SELECT t['customer_id'] AS c FROM orders t",
    # a function that reaches files, URLs, settings, the clock or the catalog
    "SELECT count(*) AS n FROM read_csv_auto('/etc/passwd')",
    "SELECT count(*) AS n FROM read_csv('http://example.invalid/x.csv')",
    "SELECT read_text('/etc/passwd') AS x FROM orders",
    "SELECT count(*) AS n FROM glob('/*')",
    "SELECT getenv('HOME') AS h",
    "SELECT current_setting('home_directory') AS h",
    "SELECT name FROM duckdb_settings()",
    "SELECT name FROM pragma_table_info('orders')",
    "SELECT now() AS t FROM orders",
    "SELECT current_date AS d FROM orders",
    # the same, when a check that is normally retried stops the query first
    "SELECT sum(o.total) AS t, getenv('HOME') AS h FROM orders o JOIN items i ON o.order_id = i.order_id",
    "SELECT * FROM read_csv_auto('/etc/passwd')",
    "SELECT getenv('HOME' AS h FROM orders",
])
def test_a_security_refusal_is_never_retried(tenant, sql):
    model = Scripted(sql, GOOD)
    record = run(tenant, model)
    assert record.status in ("rejected", "failed") and record.result is None and len(model.prompts) == 1 and len(record.attempts) == 1


# One mistake of each kind that is retried: (query, what its reason says)
FIXABLE = [
    (FAN_OUT, "would count each orders row"),
    ("SELECT count(*) AS n FROM orders o JOIN items i ON o.order_id = i.qty", "not a certified join"),
    (NO_SUCH_COLUMN, "BinderException"),
    ("SELECT date_diff('day', DATE '2020-01-01', DATE '2020-01-02') AS d FROM orders", "function is not allowed"),
    ("SELECT CAST(country AS INTEGER) AS n FROM orders", "ConversionException"),
    ("SELECT sum(total AS total FROM orders", "could not be parsed"),
    ("SELECT * FROM orders", "SELECT * is not allowed"),
]


@pytest.mark.parametrize(("sql", "says"), FIXABLE)
def test_a_fixable_mistake_is_retried_and_the_retry_prompt_leaks_nothing(tenant, sql, says):
    model = Scripted(sql, GOOD)
    record = run(tenant, model)
    assert record.status == "answered" and len(model.prompts) == 2 and says in record.attempts[0]["reason"]
    retry = model.prompts[1]
    assert "customer_id" not in retry.lower() and not any(value in retry for value in CANARIES)
    assert "France" not in retry and "Germany" not in retry  # nor any other stored value, such as one an engine message would quote


@pytest.mark.parametrize("error", ["query failed: PermissionException", "query failed: OutOfMemoryException", "cost estimate failed"])
def test_an_engine_error_the_model_cannot_fix_is_not_retried(tenant, error):
    from dataclasses import replace

    model = Scripted(GOOD, GOOD)
    record = run(replace(tenant, gateway=Raising(ExecutionError(error))), model)
    assert record.status == "failed" and len(model.prompts) == 1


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
    assert [(a.outcome, a.sql) for a in outcome.evidence.attempts] == [("rejected", FAN_OUT), ("answered", GOOD)]
    assert len(_standard(base, None, run(tenant, Scripted(GOOD))).assumptions) == 1  # a first-time answer carries no extra note
