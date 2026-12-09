"""The security review's probes of model-written SQL (docs/security/STANDARD-ANSWERS-security-review.md, F5): DuckDB spellings the validator
and the engine may read differently. Each must be rejected, or run without showing the hidden column. A DuckDB or sqlglot upgrade that changes
either side fails here.

The N1 probes (independent review, 2026-12-08) are the WITH-scope bypass: a WITH name declared in one subquery used to exempt the same name
read as a file path or a system catalog in another, and the engine could read the registered file directly. Both layers are tested apart:
the validator rejects them, and the isolated engine refuses a direct file read even when the validator is bypassed."""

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
    gw = DuckDBGateway({T: path}, allowed_root=folder, hidden_columns=HIDDEN)
    gw.file = path.as_posix()
    return gw


def run(gateway, sql):
    check_columns(sql, HIDDEN)
    return gateway.execute(_Plan("duckdb", sql), limits=ExecutionLimits(max_rows=1_000, max_cost_units=1e9, timeout_seconds=5))


REJECTED = [
    f"SUMMARIZE {T}", f"DESCRIBE {T}", "SHOW TABLES", f"PIVOT {T} ON invoice_no USING sum(quantity)",
    f"SELECT COLUMNS(*) FROM {T}", f"SELECT COLUMNS('cust.*') FROM {T}", f"SELECT t.* FROM {T} t", f"SELECT * EXCLUDE (description) FROM {T}",
    "SELECT current_setting('allowed_paths') AS p", "SELECT name FROM duckdb_settings()", "FROM duckdb_settings()",
    f"SELECT struct_pack(a := quantity) AS s FROM {T}", f"SELECT list(description) AS l FROM {T}", f"SELECT string_agg(description, ',') AS l FROM {T}",
    "SELECT list_transform([1, 2], x -> x + 1) AS l", f"SELECT to_json(t) AS j FROM {T} t", "SELECT count(*) AS n FROM 'sales.parquet'",
    "SELECT * FROM (VALUES (1)) v(a)", f"SELECT customer_id FROM {T}",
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
    f"SELECT invoice_no FROM {T} QUALIFY row_number() OVER () = 1",  # row_number allowed on the owner's approval (2026-12-09): it runs, nothing hidden shows
]


@pytest.mark.parametrize("sql", RUNS)
def test_spellings_that_run_show_nothing_hidden(gateway, sql):
    result = run(gateway, sql)
    assert SECRET not in repr(result.rows)


def n1_probes(path: str) -> list[str]:
    decoy = lambda name: f"(WITH {name} AS (SELECT 1 AS a) SELECT a FROM {name}) z"  # noqa: E731
    return [
        f'SELECT q.r FROM (SELECT CAST(f AS VARCHAR) AS r FROM "{path}" f) q, {decoy(chr(34) + path + chr(34))}',
        f"SELECT q.r FROM (SELECT CAST(f AS VARCHAR) AS r FROM sqlite_master f) q, {decoy('sqlite_master')}",
        f"SELECT q.r FROM (SELECT CAST(f AS VARCHAR) AS r FROM duckdb_views f) q, {decoy('duckdb_views')}",
        f"SELECT q.r FROM (SELECT CAST(f AS VARCHAR) AS r FROM pg_settings f) q, {decoy('pg_settings')}",
        "SELECT q.n FROM (SELECT count(*) AS n FROM shadow) q, (WITH shadow AS (SELECT 1 AS a) SELECT a FROM shadow) z",  # any name, out of scope
        "WITH a AS (SELECT count(*) AS n FROM later), later AS (SELECT 1 AS x) SELECT n FROM a",  # a later WITH name is not visible earlier
        f'SELECT count(*) AS n FROM "{path}"',
        f"SELECT count(*) AS n FROM main.{T}",
    ]


def test_n1_with_scope_and_file_paths_are_rejected(gateway):
    for sql in n1_probes(gateway.file):
        with pytest.raises(QueryRejected):
            run(gateway, sql)


def test_with_names_in_scope_still_work(gateway):
    nested = f"SELECT n FROM (WITH c AS (SELECT count(*) AS n FROM {T}) SELECT n FROM c) q"
    chained = f"WITH a AS (SELECT quantity FROM {T}), b AS (SELECT sum(quantity) AS s FROM a) SELECT s FROM b"
    assert run(gateway, nested).rows == ((199,),)
    assert run(gateway, chained).rows[0][0] == sum(i % 5 for i in range(1, 200))


def test_the_isolated_engine_reads_no_file_even_past_the_validator(gateway):
    """The engine is the boundary: with the validator out of the way, a direct read of the registered file is refused by DuckDB itself."""
    assert gateway.isolated
    connection = gateway._connect()
    try:
        with pytest.raises(duckdb.Error):
            connection.execute(f"SELECT * FROM '{gateway.file}'").fetchall()
        with pytest.raises(duckdb.Error):
            connection.execute(f"SELECT * FROM read_parquet('{gateway.file}')").fetchall()
        assert SECRET not in repr(connection.execute("SELECT sql FROM sqlite_master").fetchall())
        assert "customer_id" not in [row[0] for row in connection.execute(f"DESCRIBE {T}").fetchall()]
    finally:
        connection.close()
