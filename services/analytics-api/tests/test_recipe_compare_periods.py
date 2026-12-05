"""The compare-periods recipe: every step is an ordinary governed run, and the arithmetic is checked against a key computed outside the product."""

from __future__ import annotations

from decimal import Decimal

import duckdb
import pytest
from reference_stack import e2e_duckdb as e
from reference_stack import e2e_online_retail as retail
from reference_stack.e2e_duckdb import PURPOSE, URL

CONTRACT = {"contract_id": "online-retail-ii", "contract_version": "2026-11-28"}


@pytest.fixture(scope="module")
def data(tmp_path_factory):
    out = tmp_path_factory.mktemp("recipe")
    con = duckdb.connect()
    con.execute("""CREATE TABLE t AS SELECT i AS row_id, 'INV' || (i % 40) AS invoice_no, 'S' || i AS stock_code, 'item' AS description,
        CASE WHEN i % 10 = 0 THEN -2 ELSE 3 END AS quantity,
        TIMESTAMP '2010-12-01' + INTERVAL (i * 7) HOUR AS invoice_ts, CAST(2.5 AS DECIMAL(12,4)) AS unit_price,
        CASE WHEN i % 5 = 0 THEN NULL ELSE 'C' || (i % 12) END AS customer_id,
        CASE i % 3 WHEN 0 THEN 'United Kingdom' WHEN 1 THEN 'Germany' ELSE 'France' END AS country,
        CAST(CASE WHEN i % 10 = 0 THEN -2 ELSE 3 END * 2.5 AS DECIMAL(16,4)) AS line_amount, (i % 10 = 0) AS is_cancellation, 'sheet' AS source_sheet
        FROM range(1, 201) r(i)""")
    con.execute(f"COPY t TO '{(out / 'online_retail_ii.parquet').as_posix()}' (FORMAT PARQUET)")
    return out


def sales(start, end, metric="sales_amount", **extra):
    return {"dataset_id": "lines", "metrics": [{"metric_id": metric}], "semantic_contract": CONTRACT,
            "time_range": {"dimension_id": "invoice_date", "start": start, "end": end, "inclusive_end": False}, **extra}


def env_for(data, tmp_path, reply):
    ds = retail.build_certified(data)
    return e.Env(ds, tmp_path / "env", {"Q": reply}, cost_cap=1e9, confirm="habitual"), ds


def ask(env):
    body = env.ask(e.Case("Q", "What were the sales in January 2011?", "answer"))
    assert body["state"] == "terminal", body
    return body


def headers(env):
    return {"Authorization": f"Bearer {env.stack.token('requester')}", "Idempotency-Key": "recipe-test-0001"}


def post(env, path, run_id, **kw):
    return env.client.post(f"{URL}/recipes/compare-periods{path}", json={"purpose": PURPOSE, "run_id": run_id}, headers=headers(env), **kw)


def key(data, start, end):
    """Total and by-country sales for a period, straight from the file: the independent check."""
    con = duckdb.connect()
    src = f"read_parquet('{(data / 'online_retail_ii.parquet').as_posix()}')"
    where = f"NOT is_cancellation AND invoice_ts >= TIMESTAMP '{start}' AND invoice_ts < TIMESTAMP '{end}'"
    total = Decimal(str(con.execute(f"SELECT coalesce(sum(line_amount),0) FROM {src} WHERE {where}").fetchone()[0]))
    rows = {c: Decimal(str(v)) for c, v in con.execute(f"SELECT country, sum(line_amount) FROM {src} WHERE {where} GROUP BY 1").fetchall()}
    return total, rows


def test_a_month_against_the_month_before_matches_an_independent_key(data, tmp_path):
    env, _ = env_for(data, tmp_path, sales("2011-01-01T00:00:00Z", "2011-02-01T00:00:00Z"))
    base = ask(env)
    resp = post(env, "", base["run_id"])
    assert resp.status_code == 200, resp.text
    out = resp.json()
    cur_total, cur_rows = key(data, "2011-01-01", "2011-02-01")
    prev_total, prev_rows = key(data, "2010-12-01", "2011-01-01")
    assert Decimal(out["current"]["value"]) == cur_total and Decimal(out["previous"]["value"]) == prev_total
    assert Decimal(out["change"]) == cur_total - prev_total
    assert out["previous"]["start"].startswith("2010-12-01") and out["previous"]["end"].startswith("2011-01-01")
    (by_country,) = [b for b in out["breakdowns"] if b["dimension_id"] == "country"]
    moved = {m["value"]: Decimal(m["change"]) for m in by_country["movers"]}
    for country, change in moved.items():
        assert change == cur_rows.get(country, 0) - prev_rows.get(country, 0)
    assert sum(moved.values(), Decimal(0)) + Decimal(by_country["other"]["change"]) == cur_total - prev_total  # the pieces add up



def test_it_plans_without_running_and_the_same_key_replays_the_same_steps(data, tmp_path):
    env, _ = env_for(data, tmp_path, sales("2011-01-01T00:00:00Z", "2011-02-01T00:00:00Z"))
    base = ask(env)
    plan = post(env, "/plan", base["run_id"]).json()
    assert plan["steps"] == 1 + 2 * len(plan["dimensions"]) and {d["dimension_id"] for d in plan["dimensions"]} == {"country", "product"}
    first, second = post(env, "", base["run_id"]).json(), post(env, "", base["run_id"]).json()
    assert [s["run_id"] for s in first["steps"]] == [s["run_id"] for s in second["steps"]]
    assert first["steps"][0]["run_id"] == base["run_id"] and len({s["run_id"] for s in first["steps"]}) == len(first["steps"])


def test_the_steps_are_ordinary_governed_runs_with_evidence(data, tmp_path):
    env, _ = env_for(data, tmp_path, sales("2011-01-01T00:00:00Z", "2011-02-01T00:00:00Z"))
    out = post(env, "", ask(env)["run_id"]).json()
    for step in out["steps"]:
        got = env.client.get(f"{URL}/runs/{step['run_id']}", params={"purpose": PURPOSE}, headers=headers(env)).json()
        assert got["state"] == "terminal" and got["outcome"]["outcome"] == "answer"
        assert got["outcome"]["evidence"]["result_fingerprint"] == step["fingerprint"]


def test_a_period_that_is_not_a_calendar_month_compares_with_the_same_number_of_days(data, tmp_path):
    env, _ = env_for(data, tmp_path, sales("2011-01-10T00:00:00Z", "2011-01-20T00:00:00Z"))
    out = post(env, "", ask(env)["run_id"]).json()
    assert out["previous"]["start"].startswith("2010-12-31") and out["previous"]["end"].startswith("2011-01-10")
    total, _ = key(data, "2010-12-31", "2011-01-10")
    assert Decimal(out["previous"]["value"]) == total


@pytest.mark.parametrize(
    "reply, code",
    [
        (lambda: {k: v for k, v in sales("2011-01-01T00:00:00Z", "2011-02-01T00:00:00Z").items() if k != "time_range"}, "needs_a_period"),
        (lambda: sales("2011-01-01T00:00:00Z", "2011-02-01T00:00:00Z", group_by=[{"dimension_id": "country"}]), "needs_a_single_total"),
        (lambda: sales("2011-01-01T00:00:00Z", "2011-02-01T00:00:00Z", metric="distinct_invoices"), "metric_not_additive"),
        (lambda: sales("2011-01-01T00:00:00Z", "2011-02-01T00:00:00Z", metric="average_invoice_value"), "metric_not_additive"),
        (lambda: sales("2011-01-01T06:00:00Z", "2011-02-01T00:00:00Z"), "period_not_day_aligned"),
    ],
)
def test_it_refuses_what_it_cannot_compare_completely_with_a_stable_code(data, tmp_path, reply, code):
    env, _ = env_for(data, tmp_path, reply())
    body = env.ask(e.Case("Q", "What were the sales in January 2011?", "answer"))
    if body["state"] != "terminal" or body["outcome"].get("outcome") != "answer":
        pytest.skip("the base question itself was not answered under this contract")
    resp = post(env, "", body["run_id"])
    assert resp.status_code in (404, 409, 422) and resp.json()["detail"]["code"] == code


def test_a_filter_that_fixes_a_dimension_leaves_that_breakdown_out(data, tmp_path):
    reply = sales("2011-01-01T00:00:00Z", "2011-02-01T00:00:00Z", filters=[{"field_id": "lines.country", "operator": "equals", "values": ["Germany"]}])
    env, _ = env_for(data, tmp_path, reply)
    plan = post(env, "/plan", ask(env)["run_id"]).json()
    assert [d["dimension_id"] for d in plan["dimensions"]] == ["product"]


def test_another_user_cannot_start_from_someones_answer_and_an_unknown_run_is_not_found(data, tmp_path):
    env, _ = env_for(data, tmp_path, sales("2011-01-01T00:00:00Z", "2011-02-01T00:00:00Z"))
    run_id = ask(env)["run_id"]
    other = {"Authorization": f"Bearer {env.stack.token('someone-else')}", "Idempotency-Key": "recipe-test-0002"}
    resp = env.client.post(f"{URL}/recipes/compare-periods", json={"purpose": PURPOSE, "run_id": run_id}, headers=other)
    assert resp.status_code == 403 and resp.json()["detail"]["code"] == "not_run_requester"
    assert post(env, "", "0" * 32).status_code == 404


def test_an_agent_caller_cannot_confirm_a_comparison(data, tmp_path):
    env, _ = env_for(data, tmp_path, sales("2011-01-01T00:00:00Z", "2011-02-01T00:00:00Z"))
    run_id = ask(env)["run_id"]
    agent = {"Authorization": f"Bearer {env.stack.token('agent:bot')}", "Idempotency-Key": "recipe-test-0003"}
    resp = env.client.post(f"{URL}/recipes/compare-periods", json={"purpose": PURPOSE, "run_id": run_id}, headers=agent)
    assert resp.status_code == 403 and resp.json()["detail"]["code"] == "human_required"


def test_a_breakdown_whose_rows_do_not_add_to_the_total_is_left_out_not_guessed():
    from types import SimpleNamespace

    from app.runtime.recipes import _breakdown

    def answer(rows, count=None):
        return SimpleNamespace(result=SimpleNamespace(rows=rows, row_count=len(rows) if count is None else count))

    ok = _breakdown(answer([["a", "60"], ["b", "40"]]), answer([["a", "50"], ["b", "50"]]), Decimal(100), Decimal(100))
    assert ok["movers"][0]["change"] in ("10", "-10") and ok["other"]["share_of_change"] is None  # no change overall: no shares
    assert _breakdown(answer([["a", "60"]]), answer([["a", "50"]]), Decimal(100), Decimal(50)) == "does_not_add_up"
    assert _breakdown(answer([["a", "60"]], count=2000), answer([["a", "50"]]), Decimal(60), Decimal(50)) == "too_many_values"
    assert _breakdown(answer([[f"r{i}", "1"] for i in range(1000)]), answer([["a", "50"]]), Decimal(1000), Decimal(50)) == "too_many_values"  # exactly at the row limit
    assert _breakdown(answer([["a", "x"]]), answer([["a", "50"]]), Decimal(60), Decimal(50)) == "not_a_plain_breakdown"
    top = _breakdown(answer([[f"r{i}", str(i)] for i in range(10)]), answer([[f"r{i}", "0"] for i in range(10)]), Decimal(45), Decimal(0))
    assert len(top["movers"]) == 5 and top["other"]["rows"] == 5 and top["movers"][0]["value"] == "r9"
    assert sum(Decimal(m["change"]) for m in top["movers"]) + Decimal(top["other"]["change"]) == Decimal(45)
