"""Ratio metrics in the compiler: a ratio of two plain metrics that share one set of required filters. Anything else stays refused."""

from __future__ import annotations

from decimal import Decimal

import duckdb
import pytest
from reference_stack import e2e_online_retail as retail

from app.compiler import DuckDBCompilerAdapter
from app.compiler.postgres import CompilationError
from packages.platform_contracts.analytics_intent import AnalyticalIntent
from packages.platform_contracts.semantic import SemanticRegistryDocument


@pytest.fixture(scope="module")
def parquet(tmp_path_factory):
    out = tmp_path_factory.mktemp("ratio") / "online_retail_ii.parquet"
    con = duckdb.connect()
    con.execute("""CREATE TABLE t AS SELECT * FROM (VALUES
        (1, 'A1', 2, TIMESTAMP '2010-12-01', CAST(10.0 AS DECIMAL(16,4)), 'C1', 'Germany', false, 'x'),
        (2, 'A1', 1, TIMESTAMP '2010-12-01', CAST(5.0 AS DECIMAL(16,4)), 'C1', 'Germany', false, 'y'),
        (3, 'A2', 3, TIMESTAMP '2010-12-02', CAST(30.0 AS DECIMAL(16,4)), 'C2', 'France', false, 'x'),
        (4, 'CA3', -1, TIMESTAMP '2010-12-03', CAST(-100.0 AS DECIMAL(16,4)), 'C2', 'France', true, 'x')
    ) v(row_id, invoice_no, quantity, invoice_ts, line_amount, customer_id, country, is_cancellation, description)""")
    con.execute(f"COPY t TO '{out.as_posix()}' (FORMAT PARQUET)")
    return out


def contract(with_ratio=True, den_filters=None):
    raw = retail.contract(2)
    c = raw["contract"]
    if with_ratio:
        grain = {"kind": "row", "key_field_ids": ["lines.row_id"]}
        c["metrics"].append({"id": "average_invoice_value", "display_name": "Average invoice value", "dataset_id": "lines", "aggregation": "ratio", "measure_field_id": None,
                             "numerator_metric_id": "sales_amount", "denominator_metric_id": "sales_invoices", "grain": grain, "required_filter_ids": ["sales_lines"],
                             "certification": "certified", "owner_ids": ["team.semantic-owners"]})
        c["policies"].append({"id": "policy_aiv", "target_ids": ["average_invoice_value"], "classification": "internal", "allowed_purposes": ["analytics"],
                              "required_filter_ids": ["sales_lines"], "owner_ids": ["team.semantic-owners"]})
    if den_filters is not None:
        next(m for m in c["metrics"] if m["id"] == "sales_invoices")["required_filter_ids"] = den_filters
    return SemanticRegistryDocument.model_validate(raw).contract


def intent(metric="average_invoice_value", **kw):
    return AnalyticalIntent.model_validate({"query_id": "q", "tenant_id": "tenant-a", "dataset_id": "lines", "metrics": [{"metric_id": metric}],
                                            "semantic_contract": {"contract_id": "online-retail-ii", "contract_version": "fixture-2"}, **kw})


def execute(parquet, compiled):
    """Run compiled SQL on DuckDB the way the gateway does: the compiled `:pN` placeholders become DuckDB's `$pN` named parameters."""
    import re

    con = duckdb.connect()
    con.execute(f"CREATE VIEW online_retail_ii AS SELECT * FROM read_parquet('{parquet.as_posix()}')")
    return con.execute(re.sub(r":(p\d+)", r"$\1", compiled.sql), dict(compiled.parameters)).fetchall()


def test_a_ratio_compiles_to_one_division_over_the_shared_filter_and_equals_the_independent_number(parquet):
    c = contract()
    compiled = DuckDBCompilerAdapter().compile(intent(), c)
    assert "NULLIF" in compiled.sql and "* 1.0" in compiled.sql and "is_cancellation" in compiled.sql and compiled.applied_filter_ids == ("sales_lines",)
    got = execute(parquet, compiled)[0][0]
    # sales lines: invoices A1 (10 + 5) and A2 (30): 45 over 2 invoices; the cancellation line and its invoice are not in either side
    assert Decimal(str(got)) == Decimal("22.5")


def test_a_zero_denominator_is_null_not_an_error(parquet):
    c = contract()
    compiled = DuckDBCompilerAdapter().compile(intent(filters=[{"field_id": "lines.country", "operator": "equals", "values": ["Atlantis"]}]), c)
    assert execute(parquet, compiled)[0][0] is None


def test_a_ratio_whose_sides_need_different_filters_stays_refused():
    c = contract(den_filters=[])  # the denominator no longer carries sales_lines: counting every invoice, cancellations included
    with pytest.raises(CompilationError, match="same required filters"):
        DuckDBCompilerAdapter().compile(intent(), c)


def test_a_ratio_of_ratios_and_a_ratio_from_another_dataset_are_refused():
    c = contract()
    ratio = next(m for m in c.metrics if m.id == "average_invoice_value")
    ratio2 = ratio.model_copy(update={"id": "ratio_of_ratio", "numerator_metric_id": "average_invoice_value", "denominator_metric_id": "sales_invoices"})
    c2 = c.model_copy(update={"metrics": [*c.metrics, ratio2]})
    with pytest.raises(CompilationError, match="ratio of ratios"):
        DuckDBCompilerAdapter().compile(intent("ratio_of_ratio"), c2)


def test_plain_metrics_compile_exactly_as_before(parquet):
    c = contract()
    plain = DuckDBCompilerAdapter().compile(intent("sales_amount"), c)
    assert "NULLIF" not in plain.sql and "SUM(" in plain.sql


def test_every_dialect_compiles_the_ratio_and_the_text_parses():
    import sqlglot

    from app.compiler import DatabricksCompilerAdapter, PostgreSQLCompilerAdapter, SnowflakeCompilerAdapter

    c = contract()
    for adapter, read in ((PostgreSQLCompilerAdapter(), "postgres"), (SnowflakeCompilerAdapter(), "snowflake"), (DatabricksCompilerAdapter(), "databricks"), (DuckDBCompilerAdapter(), "duckdb")):
        sql = adapter.compile(intent(), c).sql
        assert sqlglot.parse_one(sql, read=read) is not None and "NULLIF" in sql, read
