"""Dialect-aware read-only query shape validation for execution gateways.

Distinct from `app.analytics.safety`, which is bound to the legacy Olist schema:
this validator takes the physical-table allowlist from the caller (derived from
the certified contract) and is the last guard before a driver sees SQL.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Callable, Iterable

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

from app.execution.gateway import QueryRejected

_ROOTS = (exp.Select, exp.Union, exp.Intersect, exp.Except)
_FORBIDDEN = tuple(
    node
    for node in (
        exp.Insert,
        exp.Update,
        exp.Delete,
        exp.Create,
        exp.Drop,
        exp.Alter,
        exp.TruncateTable,
        exp.Command,
        exp.Transaction,
        exp.Commit,
        exp.Rollback,
        exp.Grant,
        exp.Copy,
        exp.Set,
        exp.Use,
        exp.Pragma,
        exp.Attach,
        exp.Detach,
        exp.Into,
        exp.Lock,
    )
    if node is not None
)
_PLAIN_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_CATALOG_PREFIXES = ("duckdb_", "pg_", "sqlite_")
_CATALOG_NAMES = frozenset({"information_schema", "main", "memory", "system", "temp"})
DEFAULT_ALLOWED_FUNCTIONS = frozenset(
    {
        "abs",
        "arg_max",
        "arg_min",
        "avg",
        "case",
        "cast",
        "ceil",
        "coalesce",
        "concat",
        "count",
        "date_part",
        "date_trunc",
        "datediff",  # date_diff
        "extract",
        "first_value",
        "floor",
        "generate_series",  # and range: only as a table with literal bounds, see _series_rows
        "greatest",
        "if",
        "lag",
        "last_value",
        "lead",
        "least",
        "length",
        "dayname",
        "lower",
        "max",
        "median",
        "min",
        "mode",
        "ntile",
        "nullif",
        "percentile_cont",  # quantile_cont
        "dense_rank",
        "rank",
        "replace",
        "round",
        "row_number",
        "stddev",
        "stddev_pop",
        "stddev_samp",
        "substring",
        "sum",
        "time_to_str",  # strftime
        "timestamp_trunc",
        "trim",
        "upper",
    }
)
# The second list (WP-B1, owner approval `standard_sql_w2b_function_list`, 2026-12-09) also names list and string_agg. They stay refused
# for now: they pack a whole column into one cell, which gets round the result row limit. The coordinator put that back to the owner.
MAX_SERIES_ROWS = 100_000  # all range / generate_series tables of one query, multiplied together
_UNIT_SECONDS = {"second": 1, "minute": 60, "hour": 3_600, "day": 86_400, "week": 604_800, "month": 28 * 86_400, "year": 365 * 86_400}  # month, year: the shortest, so the count is never low


def validate_read_only_sql(
    sql: str,
    *,
    dialect: str,
    allowed_tables: Iterable[str],
    allowed_functions: Iterable[str] = DEFAULT_ALLOWED_FUNCTIONS,
    case_sensitive_quoted: bool = False,
) -> exp.Expression:
    """Return the parsed tree for one read-only query or raise `QueryRejected`.

    By default table names compare case-insensitively (right for DuckDB). With `case_sensitive_quoted` (PostgreSQL), a quoted
    name must equal an allowlist entry exactly, because `"Orders"` and `orders` are different tables there; unquoted names are
    folded to lower case, as the server does, and `allowed_tables` entries are then taken as exact physical names.
    """
    try:
        statements = sqlglot.parse(sql, read=dialect)
    except SqlglotError as exc:
        raise QueryRejected("query could not be parsed") from exc
    if len(statements) != 1 or statements[0] is None:
        raise QueryRejected("exactly one statement is required")
    tree = statements[0]
    if not isinstance(tree, _ROOTS):
        raise QueryRejected("only read-only queries are allowed")
    if any(isinstance(node, _FORBIDDEN) for node in tree.walk()):
        raise QueryRejected("only read-only queries are allowed")

    permitted_functions = {name.lower() for name in allowed_functions}
    for function in tree.find_all(exp.Func):
        if isinstance(function, (exp.Binary, exp.Unary, exp.Exists)):  # operators (AND, +, NOT) and the EXISTS predicate are not calls
            continue
        name = function.name if isinstance(function, exp.Anonymous) else function.sql_name()
        if name.lower() not in permitted_functions:
            raise QueryRejected(f"function is not allowed: {name.lower()}")
        if isinstance(function, (exp.ArgMax, exp.ArgMin)) and function.args.get("count") is not None:
            raise QueryRejected(f"{name.lower()} takes two arguments; the form that returns a list is not allowed")
    _check_series(tree, dialect)

    def fold(identifier: exp.Expression) -> str:
        name = identifier.name
        return name if case_sensitive_quoted and getattr(identifier, "quoted", False) else name.lower()

    for cte in tree.find_all(exp.CTE):
        alias = cte.args.get("alias")
        name = alias.this.name if alias is not None and alias.this is not None else ""
        if not _PLAIN_NAME.match(name) or name.lower().startswith(_CATALOG_PREFIXES) or name.lower() in _CATALOG_NAMES:
            # A CTE named like a file path or a system catalog would exempt that name from the table allowlist (N1, 2026-12-08 review).
            raise QueryRejected("a WITH name must be a plain identifier")
    permitted_tables = set(allowed_tables) if case_sensitive_quoted else {name.lower() for name in allowed_tables}
    for table in tree.find_all(exp.Table):
        if isinstance(table.this, exp.GenerateSeries):
            continue  # bounded by _check_series
        if isinstance(table.this, exp.Func):
            raise QueryRejected("table-valued functions are not allowed")
        parts = (table.args.get("catalog"), table.args.get("db"), table.this)
        # Any other name (a file path, a catalog table) must be on the allowlist exactly; an allowlisted physical name may be unusual.
        qualified = ".".join(fold(part) for part in parts if part is not None and part.name)
        if not table.db and qualified in _visible_ctes(table, fold):
            continue
        if qualified not in permitted_tables:
            raise QueryRejected(f"table is not allowed: {qualified}")
    return tree


def _check_series(tree: exp.Expression, dialect: str) -> None:
    """`range` and `generate_series` make rows from nothing, so they are allowed only as a table, with literal bounds, and with at most
    `MAX_SERIES_ROWS` rows in the whole query (two series joined together multiply)."""
    total = 1
    for series in tree.find_all(exp.GenerateSeries):
        table = series.parent
        if dialect != "duckdb" or not isinstance(table, exp.Table) or table.this is not series or table.args.get("db") or table.args.get("catalog"):
            raise QueryRejected("generate_series and range are allowed only as a table in FROM")
        rows = _series_rows(series)
        if rows is None:
            raise QueryRejected("generate_series and range need literal bounds: whole numbers, or dates or timestamps with a literal INTERVAL step")
        total *= max(rows, 1)
        if total > MAX_SERIES_ROWS:
            raise QueryRejected(f"generate_series and range may make at most {MAX_SERIES_ROWS:,} rows in one query")


def _series_rows(series: exp.GenerateSeries) -> int | None:
    """The number of rows a series with literal bounds makes, or None when any bound or the step is not a literal."""
    start, end, step = series.args.get("start"), series.args.get("end"), series.args.get("step")
    first, last = integer_literal(start), integer_literal(end)
    if first is not None and last is not None:
        size = 1 if step is None else integer_literal(step)
        span = last - first
    else:
        begin, stop, size = _moment(start), _moment(end), _interval_seconds(step)
        if begin is None or stop is None:
            return None
        span = int((stop - begin).total_seconds())
    if not size:
        return None
    if size < 0:
        span, size = -span, -size
    if series.args.get("is_end_exclusive"):  # range
        return max(0, -(-span // size))
    return 0 if span < 0 else span // size + 1  # generate_series


def integer_literal(node: exp.Expression | None) -> int | None:
    """The value of a whole-number literal (with an optional minus sign), or None."""
    if isinstance(node, exp.Neg):
        value = integer_literal(node.this)
        return None if value is None else -value
    if isinstance(node, exp.Literal) and not node.is_string and node.this.isdigit():
        return int(node.this)
    return None


def _moment(node: exp.Expression | None) -> datetime | None:
    """A DATE '...' or TIMESTAMP '...' literal (without a time zone)."""
    if not (isinstance(node, exp.Cast) and isinstance(node.this, exp.Literal) and node.this.is_string):
        return None
    if node.to.sql(dialect="duckdb").upper() not in ("DATE", "TIMESTAMP"):
        return None
    try:
        value = datetime.fromisoformat(node.this.this)
    except ValueError:
        return None
    return value if value.tzinfo is None else None


def _interval_seconds(node: exp.Expression | None) -> int | None:
    if not isinstance(node, exp.Interval) or node.args.get("unit") is None or not isinstance(node.this, exp.Literal):
        return None
    unit = node.args["unit"].name.lower().removesuffix("s")
    try:
        count = int(node.this.this)
    except ValueError:
        return None
    return count * _UNIT_SECONDS[unit] if unit in _UNIT_SECONDS else None


def _visible_ctes(table: exp.Table, fold: Callable[[exp.Expression], str]) -> set[str]:
    """The WITH names a table reference can bind to: those declared on an enclosing query, and inside a WITH only the earlier ones (and
    itself when RECURSIVE). DuckDB scopes WITH names per query block; collecting them from the whole query let a name declared in one
    subquery exempt the same name read as a file path in another (N1)."""
    names: set[str] = set()
    child: exp.Expression = table
    node = table.parent
    while node is not None:
        if isinstance(node, exp.With) and isinstance(child, exp.CTE):
            ctes = list(node.expressions)
            index = next(i for i, cte in enumerate(ctes) if cte is child)
            visible = ctes[: index + 1] if node.args.get("recursive") else ctes[:index]
            names.update(fold(cte.args["alias"].this) for cte in visible if cte.args.get("alias") is not None)
        else:
            with_ = node.args.get("with_") or node.args.get("with")
            if isinstance(with_, exp.With) and with_ is not child:
                names.update(fold(cte.args["alias"].this) for cte in with_.expressions if cte.args.get("alias") is not None)
        child, node = node, node.parent
    return names
