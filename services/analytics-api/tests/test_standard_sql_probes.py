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
from app.execution.join_guard import check_joins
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


# WP-B1: the second function list and bounded series (owner approval `standard_sql_w2b_function_list`, 2026-12-09). `list` and
# `string_agg` are on that list but pack a column into one cell, so they are allowed only inside a WITH step (further below).
SECOND_LIST = {
    "dense_rank": f"SELECT dense_rank() OVER (ORDER BY quantity) AS x FROM {T}",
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
    "current_setting('allowed_paths')", "pragma_version()", "list(description)", "string_agg(description, ',')",
    "array_agg(description)", "group_concat(description)", "arg_max(description, row_id, 100)", "arg_min(description, row_id, 100)",
]


@pytest.mark.parametrize("expression", STILL_REFUSED)
def test_functions_outside_the_approval_stay_refused(gateway, expression):
    with pytest.raises(QueryRejected):
        run(gateway, f"SELECT {expression} AS x FROM {T}")


# WP-B2: WITH RECURSIVE only with a literal depth bound of 20 or less (owner approval `standard_sql_j1b_self_joins_recursion`, 2026-12-09; lowered from
# 100 to 20 by `standard_path_pilot_bar`, 2026-12-12).
def chain(*, anchor="1 AS n, 0 AS depth", step="r.n + 1, r.depth + 1", source="r", where="WHERE r.depth < 5", union="UNION ALL"):
    return f"WITH RECURSIVE r AS (SELECT {anchor} {union} SELECT {step} FROM {source} {where}) SELECT count(*) AS c FROM r"


RECURSION_ALLOWED = {
    "depth below a bound": (chain(), 6),
    "at most": (chain(where="WHERE r.depth <= 5"), 7),
    "the bound written first": (chain(where="WHERE 5 > r.depth"), 6),
    "an unqualified column": (chain(where="WHERE depth < 5 AND n < 100"), 6),
    "exactly 20": (chain(where="WHERE r.depth < 20"), 21),
    "a column list on the WITH name": ("WITH RECURSIVE r(n, depth) AS (SELECT 1, 0 UNION ALL SELECT n + 1, depth + 1 FROM r WHERE depth < 3) SELECT count(*) AS c FROM r", 4),
    "a join to a table": (f"WITH RECURSIVE r AS (SELECT row_id + 1 AS next_id, 0 AS depth FROM {T} WHERE row_id = 1 UNION ALL "
                          f"SELECT s.row_id + 1, r.depth + 1 FROM {T} s JOIN r ON s.row_id = r.next_id WHERE r.depth < 9) SELECT count(*) AS c FROM r", 10),
    "the recursive name first, with a further condition": (
        f"WITH RECURSIVE r AS (SELECT row_id + 1 AS next_id, 0 AS depth FROM {T} WHERE row_id = 1 UNION ALL "
        f"SELECT s.row_id + 1, r.depth + 1 FROM r JOIN {T} s ON r.next_id = s.row_id AND s.quantity >= 0 WHERE r.depth < 9) SELECT count(*) AS c FROM r", 10),
    "RECURSIVE written but not used": (f"WITH RECURSIVE a AS (SELECT count(*) AS c FROM {T}) SELECT c FROM a", 199),
}


@pytest.mark.parametrize(("sql", "rows"), RECURSION_ALLOWED.values(), ids=RECURSION_ALLOWED.keys())
def test_recursion_with_a_literal_depth_bound_runs(gateway, sql, rows):
    check_joins(sql, {T: ()}, ())
    assert run(gateway, sql).rows == ((rows,),)


RECURSION_REFUSED = {
    "no bound": chain(where=""),
    "a bound over 20": chain(where="WHERE r.depth < 21"),
    "the old bound of 100": chain(where="WHERE r.depth < 100"),
    "at most 21": chain(where="WHERE r.depth <= 21"),
    "a bound that is not a literal": chain(where=f"WHERE r.depth < (SELECT count(*) FROM {T})"),
    "a bound that is computed": chain(where="WHERE r.depth < 10 * 10"),
    "a bound inside an OR": chain(where="WHERE r.depth < 5 OR r.n > 0"),
    "a bound inside a NOT": chain(where="WHERE NOT r.depth < 5"),
    "a lower bound only": chain(where="WHERE r.depth > 5"),
    "a depth that never grows": chain(step="r.n + 1, r.depth"),
    "a depth that shrinks": chain(step="r.n + 1, r.depth - 1"),
    "a depth that grows by nothing": chain(step="r.n + 1, r.depth + 0"),
    "a depth that starts far below": chain(anchor="1 AS n, -1000000000 AS depth"),
    "a depth that starts from a column": f"WITH RECURSIVE r AS (SELECT row_id AS depth FROM {T} UNION ALL SELECT depth + 1 FROM r WHERE depth < 5) SELECT count(*) AS c FROM r",
    "a bound on a column that is not carried": chain(source=f"r JOIN {T} s ON s.row_id = r.n", where="WHERE s.quantity < 5"),
    "a second recursive member": ("WITH RECURSIVE r AS (SELECT 0 AS depth UNION ALL SELECT depth + 1 FROM r UNION ALL "
                                  "SELECT depth + 1 FROM r WHERE depth < 5) SELECT count(*) AS c FROM r"),
    "the name read twice": chain(source="r JOIN r q ON q.n = r.n"),
    "the name read in a subquery": chain(where="WHERE r.depth < 5 AND r.n IN (SELECT n FROM r)"),
    "renamed columns on the reference": chain(source="r AS q(depth, n)", step="q.n + 1, q.depth + 1", where="WHERE q.depth < 5"),
    "an aggregate in the recursive member": chain(step="max(r.n), r.depth + 1", where="WHERE r.depth < 5 GROUP BY ROLLUP (r.depth)"),
    "UNION BY NAME": chain(union="UNION ALL BY NAME", step="r.depth + 1 AS depth, r.n + 1 AS n"),
    "a star that moves the columns": chain(step="r.*", where="WHERE r.depth < 5"),
    # Found while building this: the engine never stops on this one, because USING takes depth from the other side of the join.
    "a right join that replaces the depth": ("WITH RECURSIVE r AS (SELECT 0 AS depth UNION ALL SELECT depth + 1 FROM r "
                                             "RIGHT JOIN (SELECT 0 AS depth) q USING (depth) WHERE depth < 5) SELECT count(*) AS c FROM r"),
    "a full join": chain(source=f"r FULL JOIN {T} s ON s.row_id = r.n"),
    "a natural join": chain(source="r NATURAL JOIN (SELECT 1 AS n) q"),
}


@pytest.mark.parametrize("sql", RECURSION_REFUSED.values(), ids=RECURSION_REFUSED.keys())
def test_recursion_without_a_sound_depth_bound_is_refused(sql):
    with pytest.raises(QueryRejected, match="depth bound"):
        check_joins(sql, {T: ()}, ())


# A depth bound does not bound the work if every round multiplies the rows (found in the coordinator's review of this change): each join in
# the recursive part must be an equality between a column of the recursive name and a column of a table or WITH step.
RECURSIVE_JOINS_REFUSED = {
    "ON true": f"r JOIN {T} o ON true",
    "CROSS JOIN": f"r CROSS JOIN {T} o",
    "a comma join": f"r, {T} o",
    "only an inequality": f"r JOIN {T} o ON r.depth < o.quantity",
    "an equality with a literal": f"r JOIN {T} o ON o.quantity = 1",
    "an equality within the table": f"r JOIN {T} o ON o.quantity = o.row_id",
    "an equality within the recursive name": f"r JOIN {T} o ON r.n = r.depth",
    "an equality inside an OR": f"r JOIN {T} o ON r.n = o.row_id OR true",
    "a computed side": f"r JOIN {T} o ON r.n + 0 = o.row_id",
    "unqualified columns": f"r JOIN {T} o ON n = row_id",
    "a second table with no equality": f"r JOIN {T} o ON r.n = o.row_id JOIN {T} p ON true",
    "a subquery": f"r JOIN (SELECT row_id FROM {T}) o ON r.n = o.row_id",
    "a subquery first": f"(SELECT row_id FROM {T}) o JOIN r ON r.n = o.row_id",
    "a series": "r JOIN range(100) o(i) ON r.n = o.i",
    "a lateral join": f"r JOIN LATERAL (SELECT row_id FROM {T}) o ON r.n = o.row_id",
}


@pytest.mark.parametrize("source", RECURSIVE_JOINS_REFUSED.values(), ids=RECURSIVE_JOINS_REFUSED.keys())
def test_a_recursive_part_that_could_multiply_rows_is_refused(source):
    with pytest.raises(QueryRejected, match="equality"):
        check_joins(chain(source=source), {T: ()}, ())


# `list` and `string_agg` only inside a WITH step, never in a result cell (owner approval `standard_sql_list_string_agg_in_with`,
# 2026-12-09): a cell holding a whole column gets round the result row limit.
COLLECTORS = {"list": "list(description)", "string_agg": "string_agg(description, ',')"}


def step(call, final, *, more=""):
    return f"WITH a AS (SELECT quantity AS k, {call} AS l FROM {T} GROUP BY quantity){more} {final}"


COLLECTED_ALLOWED = {
    "its length": "SELECT k, length(l) AS n FROM a",
    "len of it": "SELECT sum(len(l)) AS n FROM a",
    "a count over it": "SELECT count(l) AS n FROM a",
    "a filter on it": "SELECT k FROM a WHERE length(l) > 1",
    "a comparison in the result": "SELECT k, l IS NULL AS empty FROM a",
    "ordering by it": "SELECT k FROM a ORDER BY l LIMIT 5",
}
COLLECTED_THROUGH_STEPS = {
    "consumed in a second step": step("{call}", "SELECT k, n FROM b", more=", b AS (SELECT k, length(l) AS n FROM a)"),
    "built and consumed in one step": f"WITH a AS (SELECT length({{call}}) AS n FROM {T}) SELECT n FROM a",
    "carried through a step, then consumed": step("{call}", "SELECT length(m) AS n FROM b", more=", b AS (SELECT l AS m FROM a)"),
    "a subquery inside a step": f"WITH a AS (SELECT length((SELECT {{call}} FROM {T})) AS n) SELECT n FROM a",
}


@pytest.mark.parametrize("call", COLLECTORS.values(), ids=COLLECTORS.keys())
@pytest.mark.parametrize("final", COLLECTED_ALLOWED.values(), ids=COLLECTED_ALLOWED.keys())
def test_a_collected_value_may_be_consumed(gateway, call, final):
    sql = step(call, final)
    check_joins(sql, {T: ()}, ())
    assert run(gateway, sql).rows


@pytest.mark.parametrize("call", COLLECTORS.values(), ids=COLLECTORS.keys())
@pytest.mark.parametrize("template", COLLECTED_THROUGH_STEPS.values(), ids=COLLECTED_THROUGH_STEPS.keys())
def test_a_collected_value_may_pass_between_steps(gateway, template, call):
    assert run(gateway, template.replace("{call}", call)).rows


# {c} is the collecting call.
COLLECTED_REFUSED = {
    "at the top level": f"SELECT {{c}} AS x FROM {T}",
    "in a subquery of the final SELECT": f"SELECT x FROM (SELECT {{c}} AS x FROM {T}) q",
    "in a scalar subquery the final SELECT reads": f"WITH a AS (SELECT 1 AS k) SELECT (SELECT {{c}} FROM {T}) AS x FROM a",
    "consumed, but outside a WITH step": f"SELECT length({{c}}) AS n FROM {T}",
    "in the final WHERE": f"SELECT 1 AS n FROM {T} WHERE length((SELECT {{c}} FROM {T})) > 0",
    "in a WITH inside a subquery": f"SELECT n FROM (WITH a AS (SELECT {{c}} AS l FROM {T}) SELECT length(l) AS n FROM a) q",
    "returned": f"WITH a AS (SELECT {{c}} AS l FROM {T}) SELECT l FROM a",
    "returned under another name": f"WITH a AS (SELECT {{c}} AS l FROM {T}) SELECT l AS harmless FROM a",
    "returned in capitals": f"WITH a AS (SELECT {{c}} AS l FROM {T}) SELECT \"L\" FROM a",
    "returned through a second step": f"WITH a AS (SELECT {{c}} AS l FROM {T}), b AS (SELECT l AS m FROM a) SELECT m FROM b",
    "returned through a derived table": f"WITH a AS (SELECT {{c}} AS l FROM {T}) SELECT m FROM (SELECT l AS m FROM a) q",
    "returned through a scalar subquery": f"WITH a AS (SELECT {{c}} AS l FROM {T}) SELECT (SELECT l FROM a) AS x",
    "returned through another alias in the same step": f"WITH a AS (SELECT {{c}} AS l, l AS m FROM {T}) SELECT m FROM a",
    "cast": f"WITH a AS (SELECT {{c}} AS l FROM {T}) SELECT CAST(l AS VARCHAR) AS x FROM a",
    "inside another function": f"WITH a AS (SELECT {{c}} AS l FROM {T}) SELECT concat(l, '') AS x FROM a",
    "picked by max": f"WITH a AS (SELECT {{c}} AS l FROM {T}) SELECT max(l) AS x FROM a",
    "picked by coalesce": f"WITH a AS (SELECT {{c}} AS l FROM {T}) SELECT coalesce(l, l) AS x FROM a",
    "picked by case": f"WITH a AS (SELECT {{c}} AS l FROM {T}) SELECT CASE WHEN true THEN l END AS x FROM a",
    "a star": f"WITH a AS (SELECT {{c}} AS l FROM {T}) SELECT * FROM a",
    "a qualified star": f"WITH a AS (SELECT {{c}} AS l FROM {T}) SELECT a.* FROM a",
    "no SELECT at all": f"WITH a AS (SELECT {{c}} AS l FROM {T}) FROM a",
    "the whole row": f"WITH a AS (SELECT {{c}} AS l FROM {T}) SELECT a FROM a",
    "the whole row by its alias": f"WITH a AS (SELECT {{c}} AS l FROM {T}) SELECT CAST(z AS VARCHAR) AS x FROM a AS z",
    "the whole row of an unnamed subquery": f"WITH a AS (SELECT {{c}} AS l FROM {T}) SELECT unnamed_subquery FROM (SELECT l FROM a)",
    "a position": f"WITH a AS (SELECT {{c}} AS l FROM {T}) SELECT #1 FROM a",
    "renamed by a column list on the WITH name": f"WITH a(m) AS (SELECT {{c}} AS l FROM {T}) SELECT m FROM a",
    "renamed by a column list on the reference": f"WITH a AS (SELECT {{c}} AS l FROM {T}) SELECT m FROM a AS z(m)",
    "renamed because the name is used twice": f"WITH a AS (SELECT 1 AS l, {{c}} AS l FROM {T}) SELECT l_1 FROM a",
    "renamed because an unnamed column has the name": f"WITH a AS (SELECT true, {{c}} AS \"true\" FROM {T}) SELECT true_1 FROM a",
    "a column without a name": f"WITH a AS (SELECT {{c}} FROM {T}) SELECT length(x) AS n FROM a AS z(x)",
    "the second side of a UNION": f"WITH a AS (SELECT 'x' AS m UNION ALL SELECT {{c}}::VARCHAR FROM {T}) SELECT m FROM a",
    "the second side of a UNION in a step": f"WITH a AS (SELECT {{c}} AS l FROM {T}), b AS (SELECT 'x' AS m UNION ALL SELECT l FROM a) SELECT m FROM b",
    "the final UNION": f"WITH a AS (SELECT {{c}} AS l FROM {T}) SELECT 'x' AS m UNION ALL SELECT l::VARCHAR FROM a",
    "through VALUES": f"WITH a AS (SELECT {{c}} AS l FROM {T}), b AS (SELECT col0 FROM (VALUES ((SELECT l FROM a)))) SELECT col0 FROM b",
}


@pytest.mark.parametrize("call", COLLECTORS.values(), ids=COLLECTORS.keys())
@pytest.mark.parametrize("template", COLLECTED_REFUSED.values(), ids=COLLECTED_REFUSED.keys())
def test_a_collected_value_never_reaches_a_result_cell(gateway, template, call):
    with pytest.raises(QueryRejected):
        run(gateway, template.replace("{c}", call))


@pytest.mark.parametrize("sql", [f"SELECT max(quantity, 3) AS x FROM {T}", f"SELECT min(description, 3) AS x FROM {T}"])
def test_the_gateway_returns_no_nested_values(gateway, sql):
    """The backstop: whatever the checker lets through, a LIST, STRUCT or MAP column is not returned."""
    with pytest.raises(QueryRejected, match="single values"):
        run(gateway, sql)
