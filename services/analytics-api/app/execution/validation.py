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
        "array_agg",  # list: only inside a WITH step and never in a result cell, see _check_collected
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
        "group_concat",  # string_agg: the same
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
# The second list (WP-B1, owner approval `standard_sql_w2b_function_list`, 2026-12-09) also names list and string_agg. They pack a whole
# column into one cell, which gets round the result row limit, so the owner allowed them only inside a WITH step, never in a result cell
# (`standard_sql_list_string_agg_in_with`, 2026-12-09): see `_check_collected`.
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
    _check_collected(tree, dialect)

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


_COLLECTORS = (exp.ArrayAgg, exp.GroupConcat)  # list, array_agg; string_agg, group_concat, listagg
# What these return is one value however much goes in (a number or a true/false), so a column that holds a collected value may be read
# through them and the result is no longer a collected value.
_CONSUMERS = (exp.Length, exp.Count, exp.EQ, exp.NEQ, exp.GT, exp.GTE, exp.LT, exp.LTE, exp.Is, exp.In, exp.Like, exp.ILike, exp.Between,
              exp.Exists, exp.Not, exp.And, exp.Or)


def _check_collected(tree: exp.Expression, dialect: str) -> None:
    """`list` and `string_agg` (owner approval `standard_sql_list_string_agg_in_with`, 2026-12-09) are allowed only inside a WITH step of the
    query, and the result may not read a column that holds what they collected, except through `length` or `count` or a comparison.

    Otherwise one result cell would hold a whole column and the result row limit would mean nothing. The analysis goes by column name, so
    it over-refuses (a clean column that shares a name with a collected one is refused too) but cannot be fooled by a rename: every way
    DuckDB renames or reshapes a column (a column list, a duplicate name, a star, a whole-row reference, a position, a UNION, VALUES,
    PIVOT) is refused, whenever the query uses a collector at all. When it cannot tell, it refuses."""
    calls = [node for node in tree.find_all(*_COLLECTORS)]
    if not calls:
        return
    refused = QueryRejected(
        "list and string_agg are allowed only inside a WITH step, and what they collect may be read in the result only through length, "
        "count or a comparison (for example WITH t AS (SELECT k, string_agg(x, ',') AS xs FROM tbl GROUP BY k) SELECT k, length(xs) AS n FROM t)")
    with_ = tree.args.get("with_") or tree.args.get("with")
    steps = list(with_.expressions) if isinstance(with_, exp.With) else []
    if dialect != "duckdb" or not all(any(_inside(call, step) for step in steps) for call in calls):
        raise refused
    # Anything that renames or reshapes columns without naming them in a SELECT.
    for node in tree.walk():
        if (isinstance(node, exp.Star) and not isinstance(node.parent, exp.Count)) or isinstance(node, (exp.PositionalColumn, exp.Values, exp.Pivot)):
            raise refused
        if isinstance(node, exp.TableAlias) and node.args.get("columns") and not (isinstance(node.parent, exp.Table) and isinstance(node.parent.this, exp.GenerateSeries)):
            raise refused
        if isinstance(node, exp.Subquery) and isinstance(node.parent, (exp.From, exp.Join)) and not node.alias:
            raise refused  # DuckDB names it unnamed_subquery, and the whole row is a column
    sources = {node.name.lower() for node in tree.find_all(exp.Table) if node.name} | {node.alias.lower() for node in tree.find_all(exp.Table, exp.Subquery) if node.alias}
    sources |= {cte.alias.lower() for cte in tree.find_all(exp.CTE) if cte.alias}
    for column in tree.find_all(exp.Column):
        if column.name.lower() in sources:
            raise refused  # a whole-row reference, which is a STRUCT holding the collected columns
    names: set[str] = set()
    while True:  # a column is collected when its expression holds a collector or reads a collected column; repeat until nothing is added
        before = len(names)
        for select in tree.find_all(exp.Select):
            carrying = [p for p in select.expressions if _collected(p, names)]
            if not carrying:
                continue
            if select is tree or (isinstance(tree, exp.SetOperation) and select in (tree.this, tree.expression)):
                raise refused
            if _is_value(select):  # a scalar subquery: the expression around it carries the value on
                continue
            projected = [p.alias_or_name.lower() if isinstance(p, (exp.Alias, exp.Column)) else "" for p in select.expressions]
            if "" in projected or len(set(projected)) != len(projected):
                raise refused  # an unnamed or repeated name gets a name from the engine that this analysis cannot follow
            names.update(name for p, name in zip(select.expressions, projected) if _collected(p, names))
        if len(names) == before:
            break
    for union in tree.find_all(exp.SetOperation):
        if any(_collected(branch, names) for branch in (union.this, union.expression)):
            raise refused  # a UNION names its columns after the first branch, so a later one could hide a collected column
    for output in _outputs(tree):
        if any(_collected(p, names) for p in output.expressions) or not output.expressions:
            raise refused


def _inside(node: exp.Expression, ancestor: exp.Expression) -> bool:
    return any(parent is ancestor for parent in _parents(node))


def _parents(node: exp.Expression):
    parent = node.parent
    while parent is not None:
        yield parent
        parent = parent.parent


def _outputs(tree: exp.Expression) -> list[exp.Select]:
    """The SELECTs whose columns are the result."""
    if isinstance(tree, exp.SetOperation):
        return [branch for side in (tree.this, tree.expression) for branch in _outputs(side)]
    if isinstance(tree, exp.Subquery):
        return _outputs(tree.this)
    return [tree] if isinstance(tree, exp.Select) else []


def _is_value(select: exp.Select) -> bool:
    """A scalar subquery (or one inside EXISTS or IN), whose single column is read by the expression around it."""
    parent = select.parent
    if isinstance(parent, exp.Subquery):
        return not isinstance(parent.parent, (exp.From, exp.Join, exp.CTE, exp.Subquery, exp.SetOperation, exp.Lateral))
    return isinstance(parent, (exp.Exists, exp.In))


def _collected(node: exp.Expression, names: set[str] | frozenset[str]) -> bool:
    """True when the value of `node` may hold what a collector gathered, going by column name."""
    if isinstance(node, _CONSUMERS):
        return False
    if isinstance(node, _COLLECTORS):
        return True
    if isinstance(node, exp.Column):
        return any(part.name.lower() in names for part in node.parts)
    if isinstance(node, exp.Select):
        return any(_collected(p, names) for p in node.expressions)
    if isinstance(node, exp.SetOperation):
        return _collected(node.this, names) or _collected(node.expression, names)
    return any(_collected(child, names) for child in node.iter_expressions())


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
