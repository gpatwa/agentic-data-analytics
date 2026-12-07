"""Standard answers (stage S1, `docs/design/TWO_ANSWER_PATHS_STRATEGY.md`): the model writes the query only when no certified contract covers
the question, the answer is labelled not certified, and the certified path, policy and the person's "No" are unchanged."""

from __future__ import annotations

from decimal import Decimal

import duckdb
import pytest
from reference_stack import e2e_duckdb as e
from reference_stack import e2e_online_retail as retail
from reference_stack.e2e_duckdb import PURPOSE, URL

from app.execution.gateway import QueryRejected
from app.runtime.standard_answers import Column, TenantData, build_prompt, check_columns

CONTRACT = {"contract_id": "online-retail-ii", "contract_version": "2026-11-28"}
PRICE_Q = "What is the average unit price of items sold?"
PRICE_SQL = "SELECT ROUND(AVG(unit_price), 2) AS average_unit_price FROM online_retail_ii WHERE NOT is_cancellation AND quantity > 0"
CERTIFIED_Q = "What were the sales in January 2011?"
STANDARD = {
    PRICE_Q: {"sql": PRICE_SQL, "reading": "The average unit price over sold lines."},
    "Which customers spent the most?": {"sql": "SELECT customer_id, SUM(line_amount) AS spent FROM online_retail_ii GROUP BY customer_id ORDER BY spent DESC LIMIT 10", "reading": "Spend per customer."},
    "Show me every line": {"sql": "SELECT * FROM online_retail_ii LIMIT 5", "reading": "All columns."},
    "Delete the cancellations": {"sql": "DELETE FROM online_retail_ii WHERE is_cancellation", "reading": "Remove cancellations."},
    "Read another file": {"sql": "SELECT count(*) AS n FROM read_csv_auto('/etc/passwd')", "reading": "Count lines of a file."},
    "What is the weather?": {"cannot_answer": True, "reason": "no weather data"},
    # The certified path would answer this; if the standard path ever ran for it, this wrong SQL would show (it must not).
    CERTIFIED_Q: {"sql": "SELECT 999 AS wrong", "reading": "Never used."},
}


@pytest.fixture(scope="module")
def data(tmp_path_factory):
    out = tmp_path_factory.mktemp("standard")
    con = duckdb.connect()
    con.execute("""CREATE TABLE t AS SELECT i AS row_id, 'INV' || (i % 40) AS invoice_no, 'S' || (i % 7) AS stock_code, 'item' AS description,
        CASE WHEN i % 10 = 0 THEN -2 ELSE 3 END AS quantity,
        TIMESTAMP '2010-12-01' + INTERVAL (i * 7) HOUR AS invoice_ts, CAST(1.5 + (i % 4) AS DECIMAL(12,4)) AS unit_price,
        CASE WHEN i % 5 = 0 THEN NULL ELSE 'C' || (i % 12) END AS customer_id,
        CASE i % 3 WHEN 0 THEN 'United Kingdom' WHEN 1 THEN 'Germany' ELSE 'France' END AS country,
        CAST(CASE WHEN i % 10 = 0 THEN -2 ELSE 3 END * 2.5 AS DECIMAL(16,4)) AS line_amount, (i % 10 = 0) AS is_cancellation, 'sheet' AS source_sheet
        FROM range(1, 201) r(i)""")
    con.execute(f"COPY t TO '{(out / 'online_retail_ii.parquet').as_posix()}' (FORMAT PARQUET)")
    return out


def certified_reply():
    return {"dataset_id": "lines", "metrics": [{"metric_id": "sales_amount"}], "semantic_contract": CONTRACT,
            "time_range": {"dimension_id": "invoice_date", "start": "2011-01-01T00:00:00Z", "end": "2011-02-01T00:00:00Z", "inclusive_end": False}}


def make_env(data, tmp_path, *, certified_only=False, confirm="habitual", standard=STANDARD):
    ds = retail.build_certified(data)
    replies = {"CERT": certified_reply()}
    return e.Env(ds, tmp_path / "env", replies, cost_cap=1e9, confirm=confirm, standard=standard, certified_only=certified_only)


def ask(env, question, user="requester", key=None):
    env.n += 1
    env.current = "CERT" if question == CERTIFIED_Q else ""
    headers = {"Authorization": f"Bearer {env.stack.token(user)}", "Idempotency-Key": key or f"std-test-{env.n:06d}"}
    body = env.client.post(f"{URL}/analyze", json={"request_text": question, "purpose": PURPOSE}, headers=headers).json()
    if body.get("state") == "waiting_clarification" and env.confirm:
        (q,) = body["outcome"]["questions"]
        auth = {"Authorization": f"Bearer {env.stack.token(user)}"}
        body = env.client.post(f"{URL}/runs/{body['run_id']}/clarify", json={"purpose": PURPOSE, "ambiguity_code": "interpretation", "selected_id": q["choices"][0]["id"]}, headers=auth).json()
    return body


def test_an_uncovered_question_gets_a_standard_answer_labelled_not_certified_that_matches_an_independent_query(data, tmp_path):
    env = make_env(data, tmp_path)
    body = ask(env, PRICE_Q)
    out = body["outcome"]
    assert body["state"] == "terminal" and out["outcome"] == "answer" and out["certified"] is False
    src = f"read_parquet('{(data / 'online_retail_ii.parquet').as_posix()}')"
    (key,) = duckdb.connect().execute(f"SELECT round(avg(unit_price), 2) FROM {src} WHERE is_cancellation = false AND quantity > 0").fetchone()
    assert Decimal(out["result"]["rows"][0][0]) == Decimal(str(key))
    assert out["evidence"]["generated_sql"] == PRICE_SQL and out["evidence"]["reading"] and out["evidence"]["prompt_version"] == "standard-sql-v1"
    assert any(a.startswith("Standard answer:") and "no certified definition" in a for a in out["assumptions"])
    again = env.client.get(f"{URL}/runs/{body['run_id']}", params={"purpose": PURPOSE}, headers={"Authorization": f"Bearer {env.stack.token('requester')}"}).json()
    assert again["outcome"]["certified"] is False and again["outcome"]["result"] == out["result"]  # status returns the same answer, made once


def test_a_certified_answer_always_wins(data, tmp_path):
    env = make_env(data, tmp_path)
    out = ask(env, CERTIFIED_Q)["outcome"]
    assert out["outcome"] == "answer" and out["certified"] is True and out["evidence"]["semantic_contract_version"] == "2026-11-28"
    assert out["evidence"].get("generated_sql") is None


def test_certified_answers_only_keeps_the_refusal(data, tmp_path):
    env = make_env(data, tmp_path, certified_only=True)
    out = ask(env, PRICE_Q)["outcome"]
    assert out["outcome"] == "refuse" and not any("standard answer" in a.lower() for a in out["assumptions"])


def test_no_standard_service_means_no_standard_answers(data, tmp_path):
    env = make_env(data, tmp_path, standard=None)
    assert ask(env, PRICE_Q)["outcome"]["outcome"] == "refuse"


@pytest.mark.parametrize(("question", "reason"), [
    ("Which customers spent the most?", "column is restricted: customer_id"),
    ("Show me every line", "SELECT * is not allowed"),
    ("Delete the cancellations", "only read-only queries are allowed"),
    ("Read another file", "function is not allowed: read_csv_auto"),
])
def test_unsafe_queries_are_rejected_and_never_run(data, tmp_path, question, reason):
    env = make_env(data, tmp_path)
    out = ask(env, question)["outcome"]
    assert out["outcome"] == "refuse" and "result" not in out
    assert any(reason in a for a in out["assumptions"]), out["assumptions"]


def test_a_question_the_tables_cannot_answer_stays_a_refusal_with_the_reason(data, tmp_path):
    out = ask(make_env(data, tmp_path), "What is the weather?")["outcome"]
    assert out["outcome"] == "refuse" and any("no weather data" in a for a in out["assumptions"])


def test_saying_no_to_the_reading_runs_nothing(data, tmp_path):
    env = make_env(data, tmp_path, confirm="careful")  # careful: answers "none" when the case expects a refusal
    env.n += 1
    env.current = "CERT"
    headers = {"Authorization": f"Bearer {env.stack.token('requester')}", "Idempotency-Key": "std-test-no-000001"}
    body = env.client.post(f"{URL}/analyze", json={"request_text": "What were the sales in January 2011 for red items?", "purpose": PURPOSE}, headers=headers).json()
    if body.get("state") == "waiting_clarification":
        auth = {"Authorization": f"Bearer {env.stack.token('requester')}"}
        body = env.client.post(f"{URL}/runs/{body['run_id']}/clarify", json={"purpose": PURPOSE, "ambiguity_code": "interpretation", "selected_id": "none"}, headers=auth).json()
    out = body["outcome"]
    assert out["outcome"] == "refuse" and not any("standard answer" in a.lower() for a in out["assumptions"])
    assert env.standard.lookup(e.TENANT, body["run_id"]) is None


def test_an_agent_receives_a_standard_answer_marked_not_certified(data, tmp_path):
    out = ask(make_env(data, tmp_path), PRICE_Q, user="agent:bot")["outcome"]
    assert out["outcome"] == "answer" and out["certified"] is False


def test_only_the_requester_sees_the_rows(data, tmp_path):
    env = make_env(data, tmp_path)
    body = ask(env, PRICE_Q)
    other = env.client.get(f"{URL}/runs/{body['run_id']}", params={"purpose": PURPOSE}, headers={"Authorization": f"Bearer {env.stack.token('someone-else', groups=['analytics-reviewers'])}"})
    if other.status_code == 200:
        assert other.json()["outcome"]["outcome"] == "refuse" and "result" not in other.json()["outcome"]
    else:
        assert other.status_code == 403


def test_a_comparison_refuses_a_standard_answer(data, tmp_path):
    env = make_env(data, tmp_path)
    body = ask(env, PRICE_Q)
    resp = env.client.post(f"{URL}/recipes/compare-periods/plan", json={"purpose": PURPOSE, "run_id": body["run_id"]}, headers={"Authorization": f"Bearer {env.stack.token('requester')}"})
    assert resp.status_code == 409 and resp.json()["detail"]["code"] in {"not_certified", "run_not_answered"}


def test_the_prompt_holds_names_and_types_but_no_values_and_hides_restricted_columns():
    data = TenantData(gateway=None, tables={"t": (Column("country", "VARCHAR"), Column("customer_id", "VARCHAR"))}, vocabulary="metric sales_amount", restricted_columns=frozenset({"customer_id"}))
    prompt = build_prompt("Sales by country?", data)
    assert "country VARCHAR" in prompt and "customer_id" not in prompt and 'Request: "Sales by country?"' in prompt


def test_count_star_is_allowed_but_a_star_projection_is_not():
    check_columns("SELECT count(*) AS n FROM t", frozenset())
    with pytest.raises(QueryRejected):
        check_columns("SELECT t.* FROM t", frozenset())
