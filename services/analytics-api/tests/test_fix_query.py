"""WP-A3 (G5), "fix my query": a person's own SQL runs through the standard path's checks; a refused one is corrected by the model. Always
labelled not certified, and off wherever standard answers are off."""

from __future__ import annotations

from decimal import Decimal

import pytest
from reference_stack import e2e_duckdb as e
from reference_stack.e2e_duckdb import PURPOSE, URL
from tests.test_standard_answers import data, make_env  # noqa: F401 - `data` is a fixture
from tests.test_standard_retry import (  # noqa: F401 - `tenant` is a fixture
    CANARIES,
    FAN_OUT,
    GOOD,
    TOTAL,
    Scripted,
    tenant,
)

from app.agent_tools import AgentToolSurface
from app.agent_tools import catalogue as catalogue_module
from packages.platform_contracts import agent_tools as contract

QUESTION = "What is the total of all orders?"


@pytest.fixture
def env(data, tenant, tmp_path):  # noqa: F811
    """The reference stack's app, with the standard path pointed at the two-table tenant and a scripted model."""
    env = make_env(data, tmp_path)
    env.standard.data_for = lambda t: tenant if t == e.TENANT else None
    env.model = Scripted()
    env.standard.client_for = lambda _rid: env.model
    return env


def fix(env, sql, *, purpose=PURPOSE, user="requester"):
    return env.client.post(f"{URL}/standard-answers/fix-query", json={"purpose": purpose, "question": QUESTION, "sql": sql},
                           headers={"Authorization": f"Bearer {env.stack.token(user)}"})


def test_a_valid_query_runs_unchanged_and_the_model_is_not_asked(env):
    body = fix(env, GOOD + ";").json()
    assert body["status"] == "answered" and body["corrected"] is False and body["certified"] is False
    assert body["label"] == "your query, not certified" and body["sql"] == GOOD
    assert Decimal(body["result"]["rows"][0][0]) == TOTAL and env.model.prompts == []
    assert [a["outcome"] for a in body["attempts"]] == ["answered"]


def test_a_fan_out_query_comes_back_corrected(env):
    env.model.replies = [GOOD]
    body = fix(env, FAN_OUT).json()
    assert body["status"] == "answered" and body["corrected"] is True and body["certified"] is False
    assert body["label"] == "corrected query, not certified" and body["sql"] == GOOD and Decimal(body["result"]["rows"][0][0]) == TOTAL
    assert [(a["outcome"], a["sql"]) for a in body["attempts"]] == [("rejected", FAN_OUT), ("answered", GOOD)]
    (prompt,) = env.model.prompts
    assert "Your previous query was refused" in prompt and "would count each orders row" in prompt


def test_a_query_that_cannot_be_corrected_ends_refused_after_two_tries(env):
    env.model.replies = [FAN_OUT, FAN_OUT, GOOD]
    body = fix(env, FAN_OUT).json()
    assert body["status"] == "rejected" and body["result"] is None and len(body["attempts"]) == 3 and len(env.model.prompts) == 2


@pytest.mark.parametrize("sql", [
    "DELETE FROM orders",
    "UPDATE orders SET total = 0",
    "DROP TABLE orders",
    "INSERT INTO orders SELECT * FROM orders",
    "SELECT 1 AS x; DELETE FROM orders",
    "WITH a AS (SELECT 1 AS x) DELETE FROM orders",
    "COPY orders TO '/tmp/out.csv'",
    "SET memory_limit = '100GB'",
    "DELETE FORM orders WHERE",  # does not parse, and is still not a query
    "SELECT total FROM orders WHERE ; DROP TABLE orders",
])
def test_anything_but_one_read_only_query_is_refused_and_never_sent_to_the_model(env, sql):
    env.model.replies = [GOOD]
    body = fix(env, sql).json()
    assert body["status"] == "rejected" and body["result"] is None and "read-only" in body["reason"]
    assert env.model.prompts == []


def test_a_broken_select_is_sent_for_correction(env):
    env.model.replies = [GOOD]
    body = fix(env, "SELECT sum(total AS total FROM orders").json()
    assert body["status"] == "answered" and body["corrected"] is True


@pytest.mark.parametrize("sql", ["SELECT count(*) AS n FROM secrets", "SELECT count(*) AS n FROM read_csv_auto('/etc/passwd')", "SELECT getenv('HOME') AS h"])
def test_any_other_security_refusal_is_not_sent_to_the_model_either(env, sql):
    env.model.replies = [GOOD]
    body = fix(env, sql).json()
    assert body["status"] == "rejected" and body["result"] is None and env.model.prompts == [] and len(body["attempts"]) == 1


@pytest.mark.parametrize("sql", ["SELECT customer_id FROM orders", "SELECT t['customer_id'] AS c FROM orders t"])
def test_a_restricted_column_is_refused_and_never_sent_to_the_model(env, sql):
    env.model.replies = [GOOD]
    body = fix(env, sql).json()
    assert body["status"] in ("rejected", "failed") and body["result"] is None and env.model.prompts == []
    assert not any(value in str(body) for value in CANARIES)  # a stored customer id


def test_a_certified_only_tenant_is_refused(data, tmp_path):  # noqa: F811
    env = make_env(data, tmp_path, certified_only=True)
    response = fix(env, "SELECT count(*) AS n FROM online_retail_ii")
    assert response.status_code == 403 and response.json()["detail"] == "standard_answers_off"


def test_a_deployment_without_standard_answers_is_refused(data, tmp_path):  # noqa: F811
    env = make_env(data, tmp_path, standard=None)
    assert fix(env, "SELECT 1 AS x").status_code == 403


def test_the_purpose_and_the_token_are_checked(env):
    assert fix(env, GOOD, purpose="billing").status_code == 403
    assert env.client.post(f"{URL}/standard-answers/fix-query", json={"purpose": PURPOSE, "question": QUESTION, "sql": GOOD}).status_code == 401


def test_fixing_a_query_makes_nothing_that_can_be_certified(env):
    fix(env, GOOD)
    assert env.standard.records() == []


# ---- the agent tool ----


def call(env, sql, **changes):
    surface = AgentToolSurface(env.runtime.service())
    who = env.stack.verifier().verify(env.stack.token("agent:bot"))
    return surface.call(who, {"tool": "analytics.fix_query", "arguments": {"purpose": PURPOSE, "question": QUESTION, "sql": sql, **changes}})


def test_the_tool_returns_the_same_not_certified_result(env):
    env.model.replies = [GOOD]
    result = call(env, FAN_OUT)
    assert result.ok and result.fix.corrected and result.fix.certified is False and result.fix.sql == GOOD
    assert result.catalog_version == "agent-tools-v2" and result.run is None


def test_the_tool_is_refused_where_standard_answers_are_off(data, tmp_path):  # noqa: F811
    result = call(make_env(data, tmp_path, certified_only=True), "SELECT 1 AS x")
    assert not result.ok and (result.error.code, result.error.status) == ("standard_answers_off", 403)


def test_the_tool_rejects_extra_and_oversized_arguments(env):
    for result in (call(env, GOOD, run=True), call(env, "SELECT " + "x" * 20_000)):
        assert result.error.code == "invalid_arguments"


def test_the_tool_is_in_the_catalogue_lock():
    lock = catalogue_module.lock_payload()
    assert "analytics.fix_query" in lock["tools"] and lock["catalog_version"] == "agent-tools-v2"
    assert catalogue_module.LOCK.read_text().count("analytics.fix_query") == 1
    assert [s.name for s in contract.TOOLS][:5] == ["analytics.analyze", "analytics.status", "analytics.clarify", "analytics.review", "analytics.evidence"]
