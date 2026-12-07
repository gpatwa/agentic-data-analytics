"""Stage S3 of `docs/design/TWO_ANSWER_PATHS_STRATEGY.md`: "Verify and certify" a standard answer. Only a human certifier, never an agent and never the
asker (except in a one-person workspace); the answer becomes a contract draft, the compiler must return exactly the verified rows, and the certified
version is new: the previous one is unchanged."""

from __future__ import annotations

import dataclasses

import duckdb
import pytest
from reference_stack import e2e_duckdb as e
from reference_stack import e2e_online_retail as retail
from reference_stack.e2e_duckdb import PURPOSE, URL
from test_standard_eval import _rows

from app.runtime.certify_answer import CERTIFIER_GROUP, same_rows, translate

TOP5 = "Which 5 stock codes sold the most units in 2011?"
TOP5_SQL = ("SELECT stock_code, SUM(quantity) AS units_sold FROM online_retail_ii WHERE NOT is_cancellation AND quantity > 0 AND invoice_ts >= TIMESTAMP '2011-01-01' "
            "AND invoice_ts < TIMESTAMP '2012-01-01' GROUP BY stock_code ORDER BY units_sold DESC LIMIT 5")
BY_COUNTRY = "How many units were sold in each country?"
BY_COUNTRY_SQL = "SELECT country, SUM(quantity) AS units FROM online_retail_ii WHERE NOT is_cancellation GROUP BY country"
PRICE = "What is the average unit price of items sold?"
PRICE_SQL = "SELECT ROUND(AVG(unit_price), 2) AS average_unit_price FROM online_retail_ii WHERE NOT is_cancellation AND quantity > 0"
MAX_PRICE = "What is the highest unit price on a line over 100 units?"
MAX_PRICE_SQL = "SELECT MAX(unit_price) AS highest FROM online_retail_ii WHERE NOT is_cancellation AND quantity > 100"
STANDARD = {TOP5: {"sql": TOP5_SQL, "reading": "Units sold in 2011 per stock code, the five highest."},
            BY_COUNTRY: {"sql": BY_COUNTRY_SQL, "reading": "Units on sales lines per country."},
            PRICE: {"sql": PRICE_SQL, "reading": "The average unit price over sold lines."},
            MAX_PRICE: {"sql": MAX_PRICE_SQL, "reading": "The highest unit price on a sales line of more than 100 units."}}
CERTIFIER = ["analyst", CERTIFIER_GROUP]


@pytest.fixture(scope="module")
def data(tmp_path_factory):
    out = tmp_path_factory.mktemp("s3")
    con = duckdb.connect()
    con.execute("""CREATE TABLE t (row_id BIGINT, invoice_no VARCHAR, stock_code VARCHAR, description VARCHAR, quantity INTEGER, invoice_ts TIMESTAMP,
        unit_price DECIMAL(12,4), customer_id VARCHAR, country VARCHAR, line_amount DECIMAL(16,4), is_cancellation BOOLEAN, source_sheet VARCHAR)""")
    con.executemany("INSERT INTO t VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", _rows(3, 3000))
    con.execute(f"COPY t TO '{(out / 'online_retail_ii.parquet').as_posix()}' (FORMAT PARQUET)")
    return out


def make_env(data, tmp_path, *, single_person=False):
    return e.Env(retail.build_certified(data), tmp_path / "env", {}, cost_cap=1e9, confirm="habitual", standard=STANDARD, single_person=single_person)


def ask(env, question, user="requester", reply=None):
    env.n += 1
    env.current = "NEW" if reply else ""
    if reply:
        env.replies["NEW"] = reply
    headers = {"Authorization": f"Bearer {env.stack.token(user)}", "Idempotency-Key": f"s3-{env.n:06d}"}
    body = env.client.post(f"{URL}/analyze", json={"request_text": question, "purpose": PURPOSE}, headers=headers).json()
    if body.get("state") == "waiting_clarification":
        (q,) = body["outcome"]["questions"]
        auth = {"Authorization": f"Bearer {env.stack.token(user)}"}
        body = env.client.post(f"{URL}/runs/{body['run_id']}/clarify", json={"purpose": PURPOSE, "ambiguity_code": "interpretation", "selected_id": q["choices"][0]["id"]}, headers=auth).json()
    return body


def call(env, path, user="certifier", groups=CERTIFIER, body=None, method="post"):
    headers = {"Authorization": f"Bearer {env.stack.token(user, groups=groups)}"}
    if method == "get":
        return env.client.get(f"{URL}{path}", headers=headers)
    return env.client.post(f"{URL}{path}", json=body or {}, headers=headers)


def names(metric_id="positive_units", display="Positive-quantity units"):
    return {"metric_id": metric_id, "display_name": display, "description": "Units on sales lines with a positive quantity."}


def test_a_certifier_certifies_a_standard_answer_and_the_certified_path_then_returns_exactly_those_rows(data, tmp_path):
    env = make_env(data, tmp_path)
    asked = ask(env, TOP5)
    assert asked["outcome"]["outcome"] == "answer" and asked["outcome"]["certified"] is False
    run_id, verified = asked["run_id"], asked["outcome"]["result"]["rows"]
    preview = call(env, f"/runs/{run_id}/certify/preview", body=names()).json()
    assert preview["certifiable"] is True, preview["why_not"]
    assert {c["check"]: c["passed"] for c in preview["checks"]} == {"same_sql_same_rows": True, "compiler_reproduces_rows": True, "groups_add_up": True}
    draft = preview["draft"]
    assert draft["metric"]["aggregation"] == "sum" and draft["metric"]["measure_field_id"] == "lines.quantity"
    assert "sales_lines" in draft["metric"]["required_filter_ids"]  # the certified "not a cancellation" filter is reused, not duplicated
    assert [f["operator"] for f in draft["filters"]] == ["greater_than"] and draft["dimensions"][0]["field_id"] == "lines.stock_code"
    assert draft["intent"]["time_range"]["dimension_id"] == "invoice_date" and draft["intent"]["limit"] == 5
    old_version = preview["base_version"]

    done = call(env, f"/runs/{run_id}/certify", body={**names(), "fingerprint": preview["fingerprint"]})
    assert done.status_code == 200, done.json()
    version = done.json()["version"]
    assert version != old_version and done.json()["certified_by"] == "certifier"

    # The new version is certified, with provenance and no SQL; the previous version is still there, unchanged.
    new = env.runtime.contracts.get_certified("online-retail-ii", version)
    text = new.model_dump_json()
    assert TOP5_SQL not in text and "SELECT" not in text
    (provenance,) = new.contract.metadata["certified_from_answers"]
    assert provenance["certified_by"] == "certifier" and provenance["from_run_id"] == run_id and provenance["question"] == TOP5 and len(provenance["sql_sha256"]) == 64
    assert env.runtime.contracts.get_certified("online-retail-ii", old_version).contract.metadata == retail.build_certified(data).document.contract.metadata
    files = sorted(p.name for p in (tmp_path / "env" / "registry" / "contracts").glob("*.json"))
    assert len(files) == 2 and any(version in f for f in files)

    # From now on the certified path answers it: the model's intent names the new metric, and the compiled rows equal the verified rows.
    again = ask(env, TOP5, user="someone", reply={k: v for k, v in draft["intent"].items() if k not in ("query_id", "tenant_id")})
    out = again["outcome"]
    assert out["outcome"] == "answer" and out["certified"] is True, out
    assert same_rows(tuple(map(tuple, out["result"]["rows"])), tuple(map(tuple, verified)), ordered=True)


def test_the_groups_must_add_up_to_the_total(data, tmp_path):
    env = make_env(data, tmp_path)
    run_id = ask(env, BY_COUNTRY)["run_id"]
    preview = call(env, f"/runs/{run_id}/certify/preview", body=names("units_by_country", "Units on sales lines")).json()
    checks = {c["check"]: c for c in preview["checks"]}
    assert preview["certifiable"] and checks["groups_add_up"]["passed"] and "add up to the total" in checks["groups_add_up"]["detail"]


def test_rows_that_differ_from_what_the_compiler_returns_cannot_be_certified(data, tmp_path):
    env = make_env(data, tmp_path)
    run_id = ask(env, MAX_PRICE)["run_id"]
    record = env.standard.lookup(e.TENANT, run_id)
    tampered = dataclasses.replace(record.result, rows=((record.result.rows[0][0] + 1,),))
    env.standard._records[(e.TENANT, run_id)] = dataclasses.replace(record, result=tampered)
    preview = call(env, f"/runs/{run_id}/certify/preview", body=names("highest_price_big_lines", "Highest unit price")).json()
    failed = {c["check"] for c in preview["checks"] if not c["passed"]}
    assert preview["certifiable"] is False and failed == {"same_sql_same_rows", "compiler_reproduces_rows"} and preview["fingerprint"]
    refused = call(env, f"/runs/{run_id}/certify", body={**names("highest_price_big_lines", "Highest unit price"), "fingerprint": preview["fingerprint"]})
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "checks_failed"


def test_a_rounded_answer_is_refused_with_the_reason_and_stays_a_standard_answer(data, tmp_path):
    env = make_env(data, tmp_path)
    run_id = ask(env, PRICE)["run_id"]
    preview = call(env, f"/runs/{run_id}/certify/preview").json()
    assert preview["certifiable"] is False and preview["fingerprint"] is None and any("rounded" in w for w in preview["why_not"])


def test_only_a_human_certifier_who_did_not_ask_may_certify(data, tmp_path):
    env = make_env(data, tmp_path)
    run_id = ask(env, TOP5)["run_id"]
    assert call(env, f"/runs/{run_id}/certify/preview", user="analyst2", groups=["analyst"]).json()["detail"]["code"] == "certifier_role_required"
    assert call(env, f"/runs/{run_id}/certify/preview", user="agent:bot", groups=CERTIFIER).json()["detail"]["code"] == "human_required"
    assert call(env, "/standard-answers/worth-certifying", user="agent:bot", groups=CERTIFIER, method="get").status_code == 403
    own = ask(env, TOP5, user="certifier2")["run_id"]
    response = call(env, f"/runs/{own}/certify/preview", user="certifier2")
    assert response.status_code == 403 and response.json()["detail"]["code"] == "own_answer"


def test_in_a_one_person_workspace_the_asker_may_certify(data, tmp_path):
    env = make_env(data, tmp_path, single_person=True)
    run_id = ask(env, TOP5, user="solo")["run_id"]
    preview = call(env, f"/runs/{run_id}/certify/preview", user="solo", body=names()).json()
    assert preview["certifiable"] is True
    assert call(env, f"/runs/{run_id}/certify", user="solo", body={**names(), "fingerprint": preview["fingerprint"]}).status_code == 200


def test_the_certifier_approves_exactly_the_draft_they_were_shown(data, tmp_path):
    env = make_env(data, tmp_path)
    run_id = ask(env, TOP5)["run_id"]
    preview = call(env, f"/runs/{run_id}/certify/preview", body=names()).json()
    renamed = call(env, f"/runs/{run_id}/certify", body={**names("another_name"), "fingerprint": preview["fingerprint"]})
    assert renamed.status_code == 409 and renamed.json()["detail"]["code"] == "draft_changed"
    assert call(env, f"/runs/{run_id}/certify", body={**names(), "fingerprint": "0" * 64}).json()["detail"]["code"] == "draft_changed"
    taken = call(env, f"/runs/{run_id}/certify/preview", body=names("sales_amount", "x"))
    assert taken.status_code == 409 and taken.json()["detail"]["code"] == "metric_id_taken"
    overlapping = call(env, f"/runs/{run_id}/certify/preview", body=names("units_again", "Units sold in a year")).json()
    assert overlapping["certifiable"] is False and "overlaps a name already in the contract" in overlapping["why_not"][0]


def test_worth_certifying_groups_answers_by_query_and_says_which_can_become_definitions(data, tmp_path):
    env = make_env(data, tmp_path)
    for user in ("a1", "a2", "a2"):
        ask(env, TOP5, user=user)
    ask(env, PRICE, user="a3")
    candidates = call(env, "/standard-answers/worth-certifying", method="get").json()["candidates"]
    assert [(c["question"], c["answers"], c["people"], c["can_become_definition"]) for c in candidates] == [(TOP5, 3, 2, True), (PRICE, 1, 1, False)]
    assert all(set(c) == {"question", "reading", "answers", "people", "latest_run_id", "can_become_definition", "why_not"} for c in candidates)  # never result rows


COLUMNS = {"stock_code": "VARCHAR", "quantity": "INTEGER", "invoice_ts": "TIMESTAMP", "is_cancellation": "BOOLEAN", "country": "VARCHAR", "unit_price": "DECIMAL(12,4)",
           "customer_id": "VARCHAR"}


@pytest.mark.parametrize("sql, reason", [
    ("SELECT a.country, SUM(a.quantity) AS q FROM online_retail_ii a JOIN online_retail_ii b ON a.row_id = b.row_id GROUP BY 1", "join"),
    ("SELECT SUM(quantity) AS q FROM online_retail_ii WHERE quantity > (SELECT 1)", "subquery"),
    ("SELECT SUM(quantity) AS q FROM online_retail_ii WHERE quantity >= 10", ">= on quantity"),
    ("SELECT COUNT(DISTINCT customer_id) AS c FROM online_retail_ii", "restricted column"),
    ("SELECT COUNT(stock_code) AS c FROM online_retail_ii", "COUNT of a column"),
    ("SELECT SUM(quantity) AS q, MAX(unit_price) AS p FROM online_retail_ii", "more than one"),
    ("SELECT country, SUM(quantity) AS q FROM online_retail_ii GROUP BY country HAVING SUM(quantity) > 5", "HAVING"),
    ("SELECT country, SUM(quantity) AS q FROM online_retail_ii", "must be grouped"),
    ("SELECT SUM(quantity) AS q FROM online_retail_ii WHERE country = 'UK' OR country = 'FR'", "cannot be a certified filter"),
    ("SELECT SUM(quantity) AS q FROM online_retail_ii WHERE invoice_ts > TIMESTAMP '2011-01-01'", "must start with >="),
    ("SELECT country FROM online_retail_ii GROUP BY country", "no measure"),
])
def test_what_a_definition_cannot_hold_is_refused_with_the_reason(sql, reason):
    problems = translate(sql, table="online_retail_ii", columns=COLUMNS, restricted=frozenset({"customer_id"})).problems
    assert any(reason in p for p in problems), problems


def test_a_definition_the_contract_can_hold_is_read_into_contract_terms():
    t = translate("SELECT date_trunc('month', invoice_ts) AS m, COUNT(*) AS n FROM online_retail_ii WHERE NOT is_cancellation AND country IN ('France', 'Spain') "
                  "AND invoice_ts >= TIMESTAMP '2011-01-01' AND invoice_ts <= TIMESTAMP '2011-06-30 23:59:59' GROUP BY 1 ORDER BY 1", table="online_retail_ii", columns=COLUMNS)
    assert t.problems == [] and t.aggregation == "count" and t.groups == [("invoice_ts", "month")]
    assert t.filters == [("is_cancellation", "equals", False), ("country", "in", ["France", "Spain"])]
    assert t.time_column == "invoice_ts" and t.inclusive_end and t.sort == [("dimension", 0, "asc")] and t.limit is None
