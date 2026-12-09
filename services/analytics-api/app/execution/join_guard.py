"""Join checks for model-written SQL (the standard path), stage J1 of `docs/design/ANALYTICAL_COVERAGE_DESIGN.md`.

Two tables may be joined only on a join the certified contract states, and a sum or average must not be inflated by the join:

- A cross join or a comma-separated FROM list between two tables is refused, and so is a join on anything other than a certified key
  (this also refuses a self-join, since a certified join always connects two different tables). A many-to-many join is refused.
- Fan-out: when a query joins a table to another that has many rows for each of its rows, every row of the first is repeated. A sum, an
  average, a median or a non-distinct count over that table's columns, in the same query step, would count each row several times, so it is
  refused with the fix (aggregate the "many" table first in a WITH step and join the result). A distinct count, MIN and MAX are unaffected.

- A series (`range`, `generate_series`) joined to a table can repeat its rows too, and has no certified key, so a sum or average over a
  table's column is refused in a query step that also reads a series: aggregate the table in a WITH step and join that to the series.

The checks apply to base tables. A side that is a WITH step or a subquery has no certified keys and is not checked: that is how a correct
query aggregates first, and it is also a way round the checks, so an answer from the standard path is still labelled not certified."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

from app.execution.gateway import QueryRejected

_ONE_SIDE = {"many_to_one": "right", "one_to_many": "left"}  # one_to_one: neither side repeats the other
_INFLATED = (exp.Sum, exp.Avg, exp.Median, exp.Mode, exp.Quantile, exp.PercentileCont, exp.PercentileDisc, exp.Stddev, exp.StddevPop, exp.StddevSamp,
             exp.Variance, exp.VariancePop)


@dataclass(frozen=True)
class CertifiedJoin:
    """A join the certified contract approves, in physical names: `left.left_columns = right.right_columns`, with the contract's cardinality
    read from left to right (many_to_one: many left rows share one right row)."""

    left: str
    left_columns: tuple[str, ...]
    right: str
    right_columns: tuple[str, ...]
    cardinality: str

    def describe(self) -> str:
        keys = " AND ".join(f"{self.left}.{a} = {self.right}.{b}" for a, b in zip(self.left_columns, self.right_columns))
        words = {"many_to_one": f"many {self.left} rows to one {self.right} row", "one_to_many": f"one {self.left} row to many {self.right} rows",
                 "one_to_one": f"one {self.left} row to one {self.right} row", "many_to_many": "many to many"}
        return f"{keys} ({words.get(self.cardinality, self.cardinality)})"


def check_joins(sql: str, tables: Mapping[str, Iterable[Any]], joins: Sequence[CertifiedJoin], *, dialect: str = "duckdb") -> None:
    """Raise `QueryRejected` when the query joins tables other than on a certified join, or sums over a table a join repeats.
    `tables` maps each physical table name to its columns (objects with a `name`, or plain names)."""
    try:
        tree = sqlglot.parse_one(sql, read=dialect)
    except SqlglotError as exc:
        raise QueryRejected("query could not be parsed") from exc
    columns = {t.lower(): {str(getattr(c, "name", c)).lower() for c in cols} for t, cols in tables.items()}
    steps = {cte.alias_or_name.lower() for cte in tree.find_all(exp.CTE)}
    for select in tree.find_all(exp.Select):
        _check_step(select, columns, steps, joins)


def _check_step(select: exp.Select, columns: dict[str, set[str]], steps: set[str], joins: Sequence[CertifiedJoin]) -> None:
    base: dict[str, str] = {}  # alias -> physical table, for the base tables of this step only

    def add(source: exp.Expression | None) -> str | None:
        if isinstance(source, exp.Table) and not source.args.get("db") and source.name.lower() in columns and source.name.lower() not in steps:
            alias = source.alias_or_name.lower()
            base[alias] = source.name.lower()
            return alias
        return None

    from_ = select.args.get("from_") or select.args.get("from")
    sources = [from_.this] if from_ is not None else []
    sources += [join.this for join in select.args.get("joins") or []]
    series = any(isinstance(s, exp.Table) and isinstance(s.this, exp.GenerateSeries) for s in sources)
    if from_ is not None:
        add(from_.this)
    edges: list[tuple[str, str, str | None]] = []  # (alias, alias, the alias on the "one" side, or None)
    for join in select.args.get("joins") or []:
        earlier = dict(base)
        right = add(join.this)
        on, using = join.args.get("on"), join.args.get("using")
        if right is None:
            continue  # a WITH step or subquery: no certified keys to check against
        if on is None and not using:
            if earlier:
                raise QueryRejected("a cross join or a comma-separated list of tables is not allowed; join tables on a certified key with JOIN ... ON")
            continue
        pairs = _pairs(on, using, right, earlier, base, columns)
        if not pairs:
            if earlier:
                raise QueryRejected(f"the join to {base[right]} is not on a certified key; certified joins: {_listing(joins)}")
            continue
        for other, keys in pairs.items():
            edges.append(_certified_edge(other, right, keys, base, joins))
    if series:
        for alias, column, function in _aggregated_columns(select, base, columns):
            raise QueryRejected(
                f"{function} over {base[alias]}.{column} in a query step that also reads a generate_series or range series could count a row several times; "
                f"aggregate {base[alias]} first in a WITH step and join the result to the series")
    if not edges:
        return
    for alias, column, function in _aggregated_columns(select, base, columns):
        if _repeated(alias, edges):
            raise QueryRejected(
                f"{function} over {base[alias]}.{column} would count each {base[alias]} row once per matching row of the table it is joined to; "
                f"aggregate that table first in a WITH step and join the result")


def _pairs(on: exp.Expression | None, using: list | None, right: str, earlier: dict[str, str], base: dict[str, str],
           columns: dict[str, set[str]]) -> dict[str, set[tuple[str, str]]]:
    """Equality key pairs between the newly joined table and each earlier base table: {earlier alias: {(earlier column, right column)}}."""
    found: dict[str, set[tuple[str, str]]] = {}
    if using:
        for ident in using:
            name = ident.name.lower()
            owners = [a for a, t in earlier.items() if name in columns[t]]
            if len(owners) == 1:
                found.setdefault(owners[0], set()).add((name, name))
        return found
    for eq in (on.find_all(exp.EQ) if on is not None else ()):
        a, b = eq.this, eq.expression
        if not (isinstance(a, exp.Column) and isinstance(b, exp.Column)):
            continue
        sa, sb = _owner(a, base, columns), _owner(b, base, columns)
        if sb == right and sa in earlier:
            found.setdefault(sa, set()).add((a.name.lower(), b.name.lower()))
        elif sa == right and sb in earlier:
            found.setdefault(sb, set()).add((b.name.lower(), a.name.lower()))
    return found


def _owner(column: exp.Column, base: dict[str, str], columns: dict[str, set[str]]) -> str | None:
    if column.table:
        alias = column.table.lower()
        return alias if alias in base else None
    owners = [a for a, t in base.items() if column.name.lower() in columns[t]]
    return owners[0] if len(owners) == 1 else None


def _certified_edge(other: str, right: str, keys: set[tuple[str, str]], base: dict[str, str], joins: Sequence[CertifiedJoin]) -> tuple[str, str, str | None]:
    t_other, t_right = base[other], base[right]
    for j in joins:
        forward = j.left == t_other and j.right == t_right and keys == set(zip(j.left_columns, j.right_columns))
        backward = j.left == t_right and j.right == t_other and keys == {(b, a) for a, b in zip(j.left_columns, j.right_columns)}
        if not (forward or backward):
            continue
        if j.cardinality == "many_to_many":
            raise QueryRejected(f"the join between {t_other} and {t_right} is many to many, which would repeat rows on both sides; it is not allowed")
        side = _ONE_SIDE.get(j.cardinality)
        if side is None:
            return other, right, None
        one_table = j.right if side == "right" else j.left
        return other, right, (right if t_right == one_table else other)  # a certified join never connects a table to itself
    shown = ", ".join(f"{t_other}.{a} = {t_right}.{b}" for a, b in sorted(keys))
    raise QueryRejected(f"{shown} is not a certified join; certified joins: {_listing(joins)}")


def _listing(joins: Sequence[CertifiedJoin]) -> str:
    return "; ".join(j.describe() for j in joins) or "none"


def _repeated(alias: str, edges: list[tuple[str, str, str | None]]) -> bool:
    """True when some join reachable from this table goes from a "one" side to a "many" side, so each of its rows appears several times."""
    used: set[int] = set()  # each join is read once, in the direction leading away from the table
    todo = [alias]
    while todo:
        here = todo.pop()
        for n, (a, b, one) in enumerate(edges):
            if n in used or here not in (a, b):
                continue
            used.add(n)
            if one == here:
                return True
            todo.append(b if here == a else a)
    return False


def _aggregated_columns(select: exp.Select, base: dict[str, str], columns: dict[str, set[str]]):
    """(alias, column, function) for each aggregate in this step (not in a nested query) whose value a repeated row would change."""
    stack: list[exp.Expression] = [e for e in select.iter_expressions() if not isinstance(e, (exp.From, exp.Join))]
    while stack:
        node = stack.pop()
        if isinstance(node, (exp.Select, exp.Subquery)):
            continue
        inflated = isinstance(node, _INFLATED) or (isinstance(node, exp.Count) and not isinstance(node.this, (exp.Distinct, exp.Star)) and node.this is not None)
        if inflated:
            for column in node.find_all(exp.Column):
                alias = _owner(column, base, columns)
                if alias is not None:
                    yield alias, column.name.lower(), node.sql_name().lower() if hasattr(node, "sql_name") else type(node).__name__.lower()
            continue
        stack.extend(node.iter_expressions())
