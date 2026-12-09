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
    "SELECT count(*) AS n FROM range(1, 1e9) t(i)",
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


# WP-B1: the second function list and bounded series (owner approval `standard_sql_w2b_function_list`, 2026-12-09). `dense_rank`, `list` and
# `string_agg` are on that list but are still refused: earlier tests assert their refusal, and changing a guard test needs the owner.
SECOND_LIST = {
    "ntile": f"SELECT ntile(4) OVER (ORDER BY quantity) AS x FROM {T}",
    "first_value": f"SELECT first_value(quantity) OVER (ORDER BY row_id) AS x FROM {T}",
    "last_value": f"SELECT last_value(quantity) OVER (ORDER BY row_id) AS x FROM {T}",
    "arg_max": f"SELECT arg_max(description, row_id) AS x FROM {T}",
    "arg_min": f"SELECT arg_min(description, row_id) AS x FROM {T}",
    "quantile_cont": f"SELECT quantile_cont(quantity, 0.9) AS x FROM {T}",
    "percentile_cont": f"SELECT percentile_cont(0.9) WITHIN GROUP (ORDER BY quantity) AS x FROM {T}",
    "mode": f"SELECT mode(quantity) AS x FROM {T}",
    "stddev": f"SELECT stddev(quantity) AS x FROM {T}",
    "stddev_samp": f"SELECT stddev_samp(quantity) AS x FROM {T}",
    "stddev_pop": f"SELECT stddev_pop(quantity) AS x FROM {T}",
    "date_diff": f"SELECT date_diff('day', DATE '2024-01-01', DATE '2024-03-01') AS x FROM {T}",
    "date_part": f"SELECT date_part('year', DATE '2024-03-01') AS x FROM {T}",
    "strftime": f"SELECT strftime(DATE '2024-03-01', '%Y-%m') AS x FROM {T}",
    "substring": f"SELECT substring(description, 1, 4) AS x FROM {T}",
    "length": f"SELECT length(description) AS x FROM {T}",
    "replace": f"SELECT replace(description, 'item', 'thing') AS x FROM {T}",
    "concat": f"SELECT concat(invoice_no, ' ', description) AS x FROM {T}",
}


@pytest.mark.parametrize("sql", SECOND_LIST.values(), ids=SECOND_LIST.keys())
def test_the_second_function_list_runs_and_shows_nothing_hidden(gateway, sql):
    result = run(gateway, sql)
    assert result.rows and SECRET not in repr(result.rows)


SERIES_ALLOWED = {
    "numbers": ("SELECT count(*) AS n FROM range(1, 11) t(i)", 10),
    "one argument": ("SELECT count(*) AS n FROM range(10) t(i)", 10),
    "an inclusive series": ("SELECT count(*) AS n FROM generate_series(1, 10) t(i)", 10),
    "counting down": ("SELECT count(*) AS n FROM range(10, 0, -2) t(i)", 5),
    "exactly the cap": ("SELECT count(*) AS n FROM range(100000) t(i)", 100_000),
    "days": ("SELECT count(*) AS n FROM range(DATE '2024-01-01', DATE '2024-03-01', INTERVAL 1 DAY) t(d)", 60),
    "hours": ("SELECT count(*) AS n FROM generate_series(TIMESTAMP '2024-01-01', TIMESTAMP '2024-01-02', INTERVAL 1 HOUR) t(h)", 25),
    "months": ("SELECT count(*) AS n FROM generate_series(DATE '2024-01-01', DATE '2024-12-01', INTERVAL 1 MONTH) t(m)", 12),
    "two small series": ("SELECT count(*) AS n FROM range(100) a(i) CROSS JOIN range(1000) b(j)", 100_000),
}


@pytest.mark.parametrize(("sql", "rows"), SERIES_ALLOWED.values(), ids=SERIES_ALLOWED.keys())
def test_a_series_with_literal_bounds_within_the_cap_runs(gateway, sql, rows):
    assert run(gateway, sql).rows == ((rows,),)


SERIES_REFUSED = [
    "SELECT count(*) AS n FROM range(1, 1e9) t(i)",
    "SELECT count(*) AS n FROM range(1, 10000000) t(i)",
    "SELECT count(*) AS n FROM range(100001) t(i)",
    "SELECT count(*) AS n FROM generate_series(0, 100000) t(i)",  # inclusive: 100,001 rows
    "SELECT count(*) AS n FROM range(1000) a(i) CROSS JOIN range(1000) b(j)",  # each small, a million together
    "SELECT count(*) AS n FROM generate_series(1, num_users) t(i)",
    f"SELECT count(*) AS n FROM {T}, generate_series(1, quantity) t(i)",
    f"SELECT count(*) AS n FROM {T}, LATERAL generate_series(1, 3) t(i)",
    f"SELECT count(*) AS n FROM range((SELECT count(*) FROM {T})) t(i)",
    "SELECT count(*) AS n FROM range(10 * 1000000) t(i)",
    "SELECT generate_series(1, 100000000000) AS n",  # as a value, not a table
    "SELECT unnest(range(1, 10)) AS n",
    "SELECT count(*) AS n FROM range(DATE '1000-01-01', DATE '2024-01-01', INTERVAL 1 DAY) t(d)",
    "SELECT count(*) AS n FROM range(DATE '2024-01-01', DATE '2024-03-01', INTERVAL 1 SECOND) t(d)",
    "SELECT count(*) AS n FROM range(DATE '2024-01-01', DATE '2024-03-01') t(d)",
    "SELECT count(*) AS n FROM range(CAST('infinity' AS DATE), DATE '2024-03-01', INTERVAL 1 DAY) t(d)",
    "SELECT count(*) AS n FROM range(1, 10, 0) t(i)",
    "SELECT count(*) AS n FROM main.range(1, 10) t(i)",
]


@pytest.mark.parametrize("sql", SERIES_REFUSED)
def test_a_series_that_is_large_computed_or_not_a_table_is_refused(gateway, sql):
    with pytest.raises(QueryRejected):
        run(gateway, sql)


STILL_REFUSED = [
    "now()", "current_date", "current_timestamp", "today()", "read_text('/etc/passwd')", "read_csv('x.csv')", "getenv('HOME')",
    "current_setting('allowed_paths')", "pragma_version()", "dense_rank() OVER ()", "list(description)", "string_agg(description, ',')",
    "array_agg(description)", "group_concat(description)", "arg_max(description, row_id, 100)", "arg_min(description, row_id, 100)",
]


@pytest.mark.parametrize("expression", STILL_REFUSED)
def test_functions_outside_the_approval_stay_refused(gateway, expression):
    with pytest.raises(QueryRejected):
        run(gateway, f"SELECT {expression} AS x FROM {T}")
