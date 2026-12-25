"""A restricted field is enforced by the compiler, not only hidden from the model's prompt: never a filter, never a grouping; still allowed as the measure of a certified aggregate."""

from __future__ import annotations

import pytest
from reference_stack import e2e_online_retail as retail

from app.compiler import DuckDBCompilerAdapter
from app.compiler.postgres import CompilationError
from packages.platform_contracts.analytics_intent import AnalyticalIntent
from packages.platform_contracts.semantic import SemanticRegistryDocument


def contract(restricted_dimension=False):
    raw = retail.contract(2)
    if restricted_dimension:  # a (mistaken) dimension over a restricted field: the contract allows it, the compiler must not
        raw["contract"]["dimensions"].append({"id": "customer", "display_name": "Customer", "dataset_id": "lines", "field_id": "lines.customer_id", "entity_id": "line",
                                              "dimension_type": "categorical", "owner_ids": ["team.semantic-owners"]})
    return SemanticRegistryDocument.model_validate(raw).contract


def intent(metric="sales_amount", **kw):
    return AnalyticalIntent.model_validate({"query_id": "q", "tenant_id": "tenant-a", "dataset_id": "lines", "metrics": [{"metric_id": metric}],
                                            "semantic_contract": {"contract_id": "online-retail-ii", "contract_version": "fixture-2"}, **kw})


def test_a_filter_on_a_restricted_field_is_refused_however_the_intent_arrived():
    with pytest.raises(CompilationError, match="restricted field cannot be used in a filter"):
        DuckDBCompilerAdapter().compile(intent(filters=[{"field_id": "lines.customer_id", "operator": "equals", "values": ["12346"]}]), contract())


def test_a_grouping_by_a_restricted_field_is_refused():
    with pytest.raises(CompilationError, match="restricted field cannot be used as a grouping"):
        DuckDBCompilerAdapter().compile(intent(group_by=[{"dimension_id": "customer"}]), contract(restricted_dimension=True))


def test_a_restricted_field_is_still_the_measure_of_a_certified_aggregate_and_other_filters_are_untouched():
    q = DuckDBCompilerAdapter().compile(intent("customers"), contract())
    assert "COUNT(DISTINCT" in q.sql and "customer_id" in q.sql  # the certified distinct count of customers
    ok = DuckDBCompilerAdapter().compile(intent(filters=[{"field_id": "lines.country", "operator": "equals", "values": ["Germany"]}]), contract())
    assert "country" in ok.sql


def test_the_governed_path_refuses_it_end_to_end(tmp_path):
    import duckdb
    from reference_stack import e2e_duckdb as e

    p = tmp_path / "online_retail_ii.parquet"
    duckdb.connect().execute(f"""COPY (SELECT 1 AS row_id, 'A1' AS invoice_no, 'S1' AS stock_code, 'item' AS description, 2 AS quantity, TIMESTAMP '2010-12-01' AS invoice_ts,
        CAST(2.5 AS DECIMAL(12,4)) AS unit_price, '12346' AS customer_id, 'Germany' AS country, CAST(5.0 AS DECIMAL(16,4)) AS line_amount, false AS is_cancellation, 's' AS source_sheet)
        TO '{p.as_posix()}' (FORMAT PARQUET)""")
    ds = retail.build(tmp_path, 2)
    bad = {"dataset_id": "lines", "metrics": [{"metric_id": "sales_amount"}], "semantic_contract": {"contract_id": "online-retail-ii", "contract_version": "fixture-2"},
           "filters": [{"field_id": "lines.customer_id", "operator": "equals", "values": ["12346"]}]}
    res = e.score(ds, {"R17": bad}, cost_cap=1e9, confirm="habitual")
    r17 = next(r for r in res if r["id"] == "R17")
    assert r17["status"] == "correct_refusal" and r17["detail"] == "policy_restricted", r17  # refused, with a reason a person can read, not a generic failed run
    import tempfile
    from pathlib import Path

    out = e.Env(ds, Path(tempfile.mkdtemp()), {"R17": bad}, cost_cap=1e9, confirm="habitual").ask(next(c for c in ds.cases if c.id == "R17"))["outcome"]
    assert "restricted" in out["explanation"] and "12346" not in out["explanation"]
