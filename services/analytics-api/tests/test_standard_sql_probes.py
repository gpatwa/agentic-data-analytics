"""The security review's probes of model-written SQL (docs/security/STANDARD-ANSWERS-security-review.md, F5): DuckDB spellings the validator
and the engine may read differently. Each must be rejected, or run without showing the hidden column. A DuckDB or sqlglot upgrade that changes
either side fails here."""

from __future__ import annotations

import duckdb
import pytest

from app.execution.duckdb_gateway import DuckDBGateway
from app.execution.gateway import ExecutionLimits, QueryRejected
from app.runtime.standard_answers import _Plan, check_columns

T = "sales"
SECRET = "SECRET-CUSTOMER"
HIDDEN = frozenset({"customer_id"})


@pytest.fixture(scope="module")
def gateway(tmp_path_factory):
    folder = tmp_path_factory.mktemp("probe")
    path = folder / "sales.parquet"
    duckdb.connect().execute(f"""COPY (SELECT i AS row_id, 'INV' || (i % 7) AS invoice_no, 'item ' || i AS description, i % 5 AS quantity,
        '{SECRET}-' || i AS customer_id FROM range(1, 200) t(i)) TO '{path.as_posix()}' (FORMAT PARQUET)""")
    return DuckDBGateway({T: path}, allowed_root=folder, hidden_columns=HIDDEN)


def run(gateway, sql):
    check_columns(sql, HIDDEN)
    return gateway.execute(_Plan("duckdb", sql), limits=ExecutionLimits(max_rows=1_000, max_cost_units=1e9, timeout_seconds=5))


REJECTED = [
    f"SUMMARIZE {T}", f"DESCRIBE {T}", "SHOW TABLES", f"PIVOT {T} ON invoice_no USING sum(quantity)",
    f"SELECT COLUMNS(*) FROM {T}", f"SELECT COLUMNS('cust.*') FROM {T}", f"SELECT t.* FROM {T} t", f"SELECT * EXCLUDE (description) FROM {T}",
    "SELECT current_setting('allowed_paths') AS p", "SELECT name FROM duckdb_settings()", "FROM duckdb_settings()",
    f"SELECT struct_pack(a := quantity) AS s FROM {T}", f"SELECT list(description) AS l FROM {T}", f"SELECT string_agg(description, ',') AS l FROM {T}",
    "SELECT list_transform([1, 2], x -> x + 1) AS l", f"SELECT to_json(t) AS j FROM {T} t", "SELECT count(*) AS n FROM 'sales.parquet'",
    "SELECT * FROM (VALUES (1)) v(a)", f"SELECT invoice_no FROM {T} QUALIFY row_number() OVER () = 1", f"SELECT customer_id FROM {T}",
]


@pytest.mark.parametrize("sql", REJECTED)
def test_rejected_spellings_stay_rejected(gateway, sql):
    with pytest.raises(QueryRejected):
        run(gateway, sql)


RUNS = [
    f"FROM {T} SELECT count(*) AS n",
    f"SELECT CAST(t AS JSON) AS j FROM {T} t",
    f"SELECT quantity FROM {T} UNION ALL BY NAME SELECT 1 AS customer_id",
    f"SELECT description FROM {T} USING SAMPLE 5",
    f"SELECT #4 AS c FROM {T}",  # the last column the view has; customer_id (the 5th in the file) does not exist here
    f"SELECT t AS r FROM {T} t",
]


@pytest.mark.parametrize("sql", RUNS)
def test_spellings_that_run_show_nothing_hidden(gateway, sql):
    result = run(gateway, sql)
    assert SECRET not in repr(result.rows)
