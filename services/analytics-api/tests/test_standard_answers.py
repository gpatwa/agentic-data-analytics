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
    "Tidy up the cancellations": {"sql": "DELETE FROM online_retail_ii WHERE is_cancellation", "reading": "Remove cancellations."},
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
    assert out["evidence"]["generated_sql"] == PRICE_SQL and out["evidence"]["reading"] and out["evidence"]["prompt_version"] == "standard-sql-v6"
    assert any(a.startswith("Standard answer:") and "no certified definition" in a for a in out["assumptions"])
    again = env.client.get(f"{URL}/runs/{body['run_id']}", params={"purpose": PURPOSE}, headers={"Authorization": f"Bearer {env.stack.token('requester')}"}).json()
    assert again["outcome"]["certified"] is False and again["outcome"]["result"] == out["result"]  # status returns the same answer, made once


def test_a_certified_answer_always_wins(data, tmp_path):
    env = make_env(data, tmp_path)
    out = ask(env, CERTIFIED_Q)["outcome"]
    assert out["outcome"] == "answer" and out["certified"] is True and out["evidence"]["semantic_contract_version"] == "2026-11-28"
    assert out["evidence"].get("generated_sql") is None and out["evidence"]["attempts"] == []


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
    ("Tidy up the cancellations", "only read-only queries are allowed"),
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


def _retail_document(**changes):
    from packages.platform_contracts.semantic import SemanticRegistryDocument

    raw = {**retail.contract(3), "lifecycle": "certified"}  # a certified copy for the test; the shipped file is certified through its own gate
    for key, value in changes.items():
        raw["contract"][key] = value(raw["contract"][key])
    return SemanticRegistryDocument.model_validate(raw)


def test_the_certified_definitions_spell_out_sales_lines_and_each_metric_filter():
    import json

    from app.context.registry_context import certified_definitions

    defs = json.loads(certified_definitions(_retail_document()))
    assert defs["named_filters"]["sales_lines"] == "is_cancellation = false"
    assert defs["named_filters"]["merchandise_lines"].startswith("stock_code NOT IN ('POST', ")
    metrics = {m["metric"]: m for m in defs["metrics"]}
    assert metrics["sales_amount"]["column"] == "line_amount" and metrics["sales_amount"]["always_where"] == "is_cancellation = false"
    assert metrics["goods_sales"]["always_where"].startswith("is_cancellation = false AND stock_code NOT IN")
    assert "customers" not in metrics  # its column (customer_id) is restricted: never offered to the model
    assert "customer_id" not in certified_definitions(_retail_document())


def test_definitions_leave_out_identity_filters_and_metrics_they_cannot_state_whole():
    import json

    from app.context.registry_context import certified_definitions

    def identity_sales_filter(filters):
        for f in filters:
            if f["id"] == "sales_lines":
                f.update(value_source="identity_claim", literal_value=None)
        return filters

    defs = json.loads(certified_definitions(_retail_document(filters=identity_sales_filter)))
    assert "sales_lines" not in defs["named_filters"]
    # A metric whose required filter cannot be written out is not offered at all, rather than offered without it.
    assert not {m["metric"] for m in defs["metrics"]} & {"sales_amount", "units_sold", "goods_sales", "sales_invoices"}
    assert "invoice_lines" in {m["metric"] for m in defs["metrics"]}
    with pytest.raises(ValueError):
        from packages.platform_contracts.semantic import SemanticRegistryDocument

        certified_definitions(SemanticRegistryDocument.model_validate({**retail.contract(3), "lifecycle": "draft"}))


def test_the_prompt_carries_the_definitions_before_the_question():
    data = TenantData(gateway=None, tables={"t": (Column("is_cancellation", "BOOLEAN"),)}, definitions='{"named_filters":{"sales_lines":"is_cancellation = false"}}')
    prompt = build_prompt("Average quantity per sales line?", data)
    assert "Certified definitions" in prompt and "is_cancellation = false" in prompt
    assert prompt.index("Certified definitions") < prompt.index("Request:")


def test_the_certified_word_sold_is_offered_as_its_two_conditions():
    import json

    from reference_stack import online_retail_contract as orc

    from app.context.registry_context import certified_definitions

    doc = orc.build_sold()
    defs = json.loads(certified_definitions(doc))
    assert defs["terms"] == {"sold": "is_cancellation = false AND quantity > 0 AND line_amount > 0"}
    assert defs["named_filters"]["positive_quantity"] == "quantity > 0" and defs["named_filters"]["positive_amount"] == "line_amount > 0"
    # units_sold keeps its own certified definition: sales lines, no quantity rule
    assert {m["metric"]: m for m in defs["metrics"]}["units_sold"]["always_where"] == "is_cancellation = false"
    assert "terms" not in json.loads(certified_definitions(_retail_document()))  # no term certified, none offered


def test_a_term_with_a_filter_that_cannot_be_written_out_is_not_offered():
    import json

    from app.context.registry_context import certified_definitions

    doc = _retail_document()
    doc.contract.metadata["certification"] = {"terms": {"sold": {"filter_ids": ["sales_lines", "missing_filter"]}}}
    assert "terms" not in json.loads(certified_definitions(doc))
    doc.contract.metadata["certification"] = {"terms": {"sold": {"filter_ids": ["sales_lines"]}}}
    assert json.loads(certified_definitions(doc))["terms"] == {"sold": "is_cancellation = false"}


def test_version_2026_12_08_differs_from_2026_12_02_only_by_the_sold_filters_term_and_notes():
    import json

    from reference_stack import online_retail_contract as orc

    v2 = json.loads(orc.UNITS_CERTIFIED.read_text())
    v3 = json.loads(orc.SOLD_CERTIFIED.read_text())
    assert v3 == json.loads(json.dumps(orc.build_sold().model_dump(mode="json")))  # the shipped file is what the builder makes
    assert v3["contract"]["version"] == "2026-12-08" and v3["lifecycle"] == "certified"
    assert v3["contract"]["filters"][-2:] == [orc.POSITIVE_QUANTITY, orc.POSITIVE_AMOUNT] and v3["contract"]["metadata"]["certification"]["terms"] == orc.TERMS
    del v3["contract"]["filters"][-2:]
    v3["contract"]["metadata"]["certification"].pop("terms")
    for doc in (v2, v3):
        doc["contract"].pop("version")
        for key in ("status", "scope"):
            doc["contract"]["metadata"]["certification"].pop(key)
    assert v2 == v3


def test_version_2026_12_12_differs_from_2026_12_08_only_by_the_sold_term_and_notes():
    import json

    from reference_stack import online_retail_contract as orc

    from app.context.registry_context import certified_definitions

    v3 = json.loads(orc.SOLD_CERTIFIED.read_text())
    v4 = json.loads(orc.GOODS_SOLD_CERTIFIED.read_text())
    assert v4 == json.loads(json.dumps(orc.build_goods_sold().model_dump(mode="json")))  # the shipped file is what the builder makes
    assert v4["contract"]["version"] == "2026-12-12" and v4["lifecycle"] == "certified"
    cert = v4["contract"]["metadata"]["certification"]
    assert cert["terms"] == orc.GOODS_SOLD_TERMS and "sold_term_option_a_v4" in cert["status"]
    # 'sold' is the 2026-12-08 term plus the certified merchandise_lines filter, written out in the prompt as its NOT IN condition
    defs = json.loads(certified_definitions(orc.build_goods_sold()))
    assert defs["terms"]["sold"] == "is_cancellation = false AND quantity > 0 AND line_amount > 0 AND " + defs["named_filters"]["merchandise_lines"]
    assert defs["named_filters"]["merchandise_lines"].startswith("stock_code NOT IN ('POST'")
    assert {k: v for k, v in defs.items() if k != "terms"} == {k: v for k, v in json.loads(certified_definitions(orc.build_sold())).items() if k != "terms"}
    for doc in (v3, v4):
        doc["contract"].pop("version")
        for key in ("status", "scope", "terms"):
            doc["contract"]["metadata"]["certification"].pop(key)
    assert v3 == v4


def test_the_prompt_says_a_term_applies_when_its_word_is_used():
    data = TenantData(gateway=None, tables={"t": (Column("quantity", "INTEGER"),)}, definitions='{"terms":{"sold":"is_cancellation = false AND quantity > 0 AND line_amount > 0"}}')
    prompt = build_prompt("How many stock codes have been sold?", data)
    assert "A term (such as 'sold') applies its condition whenever the question uses that word" in prompt


@pytest.mark.parametrize("sql", [
    "SELECT median(line_amount) AS m FROM online_retail_ii",
    "SELECT dayname(invoice_ts) AS d, count(*) AS n FROM online_retail_ii GROUP BY 1",
    "SELECT stock_code, rank() OVER (ORDER BY sum(line_amount) DESC) AS r FROM online_retail_ii GROUP BY 1",
])
def test_median_dayname_and_rank_are_allowed(sql):
    from app.execution.validation import validate_read_only_sql

    validate_read_only_sql(sql, dialect="duckdb", allowed_tables={"online_retail_ii"})


@pytest.mark.parametrize("sql", [
    "SELECT now() AS t FROM online_retail_ii",
    "SELECT read_text('/etc/passwd') AS x FROM online_retail_ii",
    "SELECT md5(description) AS r FROM online_retail_ii",
])
def test_other_functions_stay_refused(sql):
    from app.execution.validation import validate_read_only_sql

    with pytest.raises(QueryRejected, match="function is not allowed"):
        validate_read_only_sql(sql, dialect="duckdb", allowed_tables={"online_retail_ii"})
