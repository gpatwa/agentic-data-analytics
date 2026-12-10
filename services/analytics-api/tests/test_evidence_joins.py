"""The answer's evidence lists the certified joins the query used (the gap left by WP-E2)."""

from __future__ import annotations

import duckdb
from reference_stack import e2e_duckdb as e
from tests.test_compiler_joins import ROWS, TABLES, contract, intent

from app.compiler import DuckDBCompilerAdapter
from app.runtime.governed_stages import CompiledPlanStore
from packages.platform_contracts.semantic import SemanticRegistryDocument


def ask_the_served_path(tmp_path, question: str, metric: str, group_by: list[str]) -> dict:
    data = tmp_path / "data"
    data.mkdir()
    con = duckdb.connect()
    sources = {}
    for name, columns in TABLES.items():
        con.execute(f"CREATE TABLE {name} ({', '.join(f'{c} {t}' for c, t in columns)})")
        con.executemany(f"INSERT INTO {name} VALUES ({', '.join('?' * len(columns))})", ROWS[name])
        sources[name] = data / f"{name}.parquet"
        con.execute(f"COPY {name} TO '{sources[name].as_posix()}' (FORMAT PARQUET)")
    home = next(m.dataset_id for m in contract().metrics if m.id == metric)
    c = contract(lambda raw: raw.update(policies=[{"id": "p", "target_ids": [metric], "classification": "internal", "allowed_purposes": ["analytics"], "owner_ids": ["team"]}]))
    case = e.Case("J1", question, "answer")
    dataset = e.Dataset("joins", SemanticRegistryDocument(lifecycle="draft", contract=c), sources, (case,), certified_by_owner=False)
    reply = {"dataset_id": home, "semantic_contract": {"contract_id": c.id, "contract_version": c.version}, "metrics": [{"metric_id": metric}],
             "group_by": [{"dimension_id": g} for g in group_by]}
    return e.Env(dataset, tmp_path / "work", {"J1": reply}, confirm="habitual").ask(case)["outcome"]


def test_an_answer_over_joined_tables_names_the_joins_in_its_evidence(tmp_path):
    outcome = ask_the_served_path(tmp_path, "What is gross sales by cuisine?", "gross_sales", ["cuisine"])
    assert outcome["outcome"] == "answer", outcome
    assert outcome["evidence"]["join_ids"] == ["items_orders", "orders_restaurants", "restaurants_cuisines"]


def test_a_one_table_answer_lists_none(tmp_path):
    outcome = ask_the_served_path(tmp_path, "What is gross sales?", "gross_sales", [])
    assert outcome["outcome"] == "answer", outcome
    assert outcome["evidence"]["join_ids"] == []


def test_a_plan_reloaded_by_another_process_keeps_its_joins():
    from sqlalchemy import create_engine, text

    engine = create_engine("sqlite://")
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE analytics_run_plans (tenant_id TEXT, run_id TEXT, reference TEXT, plan TEXT)"))
    plan = DuckDBCompilerAdapter().compile(intent("gross_sales", ["cuisine"]), contract())
    reference = CompiledPlanStore(engine).put("tenant-a", "run-1", plan)
    again = CompiledPlanStore(engine).get("tenant-a", "run-1", reference)
    assert again.applied_join_ids == plan.applied_join_ids and plan.applied_join_ids
