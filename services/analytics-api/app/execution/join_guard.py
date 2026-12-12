"""Join checks for model-written SQL (the standard path), stage J1 of `docs/design/ANALYTICAL_COVERAGE_DESIGN.md`.

Two tables may be joined only on a join the certified contract states, and a sum or average must not be inflated by the join:

- A cross join or a comma-separated FROM list between two tables is refused, and so is a join on anything other than a certified key. A
  many-to-many join is refused.
- A table joins itself only on a self-join key the certified contract states (for example lines that share an invoice number): the ON
  equalities must be exactly that key, joined with AND. Each row then repeats, so a sum, an average or a non-distinct count is refused in
  that step and in any later step that reads its rows. COUNT(*), a distinct count, MIN and MAX are allowed.
- WITH RECURSIVE needs a literal depth bound of at most 100: a column that starts at a literal, grows on every round and is filtered with
  `depth < N`. In the recursive part, each join must match a column of the recursive name to a column of a table or WITH step with `=`,
  so that a round is not multiplied by a whole table. A key with few distinct values still multiplies rows; the query time limit covers that.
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
from app.execution.validation import integer_literal

MAX_RECURSION_DEPTH = 20  # owner approval `standard_sql_j1b_self_joins_recursion`, 2026-12-09; lowered from 100 by `standard_path_pilot_bar`, 2026-12-12

_ONE_SIDE = {"many_to_one": "right", "one_to_many": "left"}  # one_to_one: neither side repeats the other
_INFLATED = (exp.Sum, exp.Avg, exp.Median, exp.Mode, exp.Quantile, exp.PercentileCont, exp.PercentileDisc, exp.Stddev, exp.StddevPop, exp.StddevSamp,
             exp.Variance, exp.VariancePop, exp.ArrayAgg, exp.GroupConcat)  # a list or string_agg over repeated rows repeats values, so its length is wrong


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


@dataclass(frozen=True)
class SelfJoinKey:
    """Columns the certified contract allows a table to be joined to itself on, in physical names: rows that share all of them."""

    table: str
    columns: tuple[str, ...]

    def describe(self) -> str:
        keys = " AND ".join(f"a.{c} = b.{c}" for c in self.columns)
        return f"{self.table} a JOIN {self.table} b ON {keys} (count rows or distinct values; never sum or average)"


def check_joins(sql: str, tables: Mapping[str, Iterable[Any]], joins: Sequence[CertifiedJoin], *, self_join_keys: Sequence[SelfJoinKey] = (),
                dialect: str = "duckdb") -> None:
    """Raise `QueryRejected` when the query joins tables other than on a certified join or self-join key, sums over rows a join repeats, or
    recurses without a depth bound.
    `tables` maps each physical table name to its columns (objects with a `name`, or plain names)."""
    try:
        tree = sqlglot.parse_one(sql, read=dialect)
    except SqlglotError as exc:
        raise QueryRejected("query could not be parsed") from exc
    for with_ in tree.find_all(exp.With):
        if with_.args.get("recursive"):
            for cte in with_.expressions:
                _check_recursion(cte)
    columns = {t.lower(): {str(getattr(c, "name", c)).lower() for c in cols} for t, cols in tables.items()}
    steps = {cte.alias_or_name.lower() for cte in tree.find_all(exp.CTE)}
    selects = list(tree.find_all(exp.Select))
    self_joined = {id(select) for select in selects if _check_step(select, columns, steps, joins, self_join_keys)}
    _check_self_joined_rows(tree, selects, self_joined)


def _check_recursion(cte: exp.CTE) -> None:
    """A WITH step that reads itself must carry a depth column that starts at a literal, grows on every round and is bounded by a literal:

        SELECT ..., 0 AS depth ... UNION ALL SELECT ..., r.depth + 1 FROM ... r ... WHERE r.depth < N   (N at most `MAX_RECURSION_DEPTH`)
    """
    name = cte.alias_or_name.lower()

    def reads(node: exp.Expression) -> list[exp.Table]:
        return [t for t in node.find_all(exp.Table) if not t.args.get("db") and t.name.lower() == name]

    if not reads(cte.this):
        return
    refused = QueryRejected(
        f"WITH RECURSIVE needs a literal depth bound: start a column at 0, add 1 to it in the recursive part, and filter that part with "
        f"WHERE depth < N, N at most {MAX_RECURSION_DEPTH}")
    body = cte.this
    if not isinstance(body, exp.Union) or body.args.get("by_name"):
        raise refused
    anchor, member = body.this, body.expression
    if not (isinstance(anchor, exp.Select) and isinstance(member, exp.Select)) or reads(anchor) or len(reads(member)) != 1:
        raise refused
    reference = reads(member)[0]
    alias = reference.args.get("alias")
    if not isinstance(reference.parent, (exp.From, exp.Join)) or reference.parent.parent is not member or (alias is not None and alias.args.get("columns")):
        raise refused
    # An aggregate can return a row from no rows (and so never stop); a nested WITH could rebind the name.
    if member.args.get("group") or member.args.get("with_") or member.args.get("with") or member.find(exp.AggFunc):
        raise refused
    # A RIGHT, FULL, USING or NATURAL join can fill the depth column from the other table, so the bound would never be reached.
    if any(j.side.upper() in ("RIGHT", "FULL") or j.args.get("using") or j.method.upper() == "NATURAL" for j in member.args.get("joins") or []):
        raise refused
    _check_recursive_joins(member, reference)
    projections = [*anchor.expressions, *member.expressions]
    if len(anchor.expressions) != len(member.expressions) or any(
            isinstance(p, exp.Star) or (isinstance(p, exp.Column) and isinstance(p.this, exp.Star)) for p in projections):
        raise refused
    names = [p.alias_or_name.lower() for p in anchor.expressions]
    listed = [c.name.lower() for c in (cte.args["alias"].args.get("columns") or [])]
    names[: len(listed)] = listed

    def is_column(node: exp.Expression, column: str) -> bool:
        return isinstance(node, exp.Column) and node.name.lower() == column and node.table.lower() in ("", reference.alias_or_name.lower())

    where = member.args.get("where")
    for part in _conjuncts(where.this if where is not None else None):
        if isinstance(part, (exp.LT, exp.LTE)):
            column, bound = part.this, integer_literal(part.expression)
        elif isinstance(part, (exp.GT, exp.GTE)):
            column, bound = part.expression, integer_literal(part.this)
        else:
            continue
        if bound is None or bound > MAX_RECURSION_DEPTH or not isinstance(column, exp.Column):
            continue
        depth = column.name.lower()
        if names.count(depth) != 1 or not is_column(column, depth):
            continue
        position = names.index(depth)
        start = integer_literal(anchor.expressions[position].unalias())
        grown = member.expressions[position].unalias()
        if start is None or start < 0 or not isinstance(grown, exp.Add):
            continue
        for side, other in ((grown.this, grown.expression), (grown.expression, grown.this)):
            step = integer_literal(other)
            if is_column(side, depth) and step is not None and step > 0:
                return
    raise refused


def _check_recursive_joins(member: exp.Select, reference: exp.Table) -> None:
    """The depth bound limits the rounds, not the rows: a join that pairs every row with a whole table multiplies them on each round. So
    every join in the recursive part must have, among the conditions joined with AND, `=` between a column of the recursive name and a column
    of the other table. Both columns are written with their alias, so it is clear which side each belongs to."""
    name = reference.name.lower()
    refused = QueryRejected(
        f"in the recursive part of WITH RECURSIVE, join only a table or WITH step, with JOIN ... ON an equality between its column and a "
        f"column of {name}, each written with its alias (for example t.manager_id = {reference.alias_or_name.lower()}.id)")
    joins = member.args.get("joins") or []
    if member.args.get("laterals"):
        raise refused
    if not joins:
        return
    from_ = member.args.get("from_") or member.args.get("from")
    sources = [from_.this, *(j.this for j in joins)]
    if not all(isinstance(s, exp.Table) and isinstance(s.this, exp.Identifier) for s in sources):
        raise refused  # a subquery, a series or a LATERAL source
    own = reference.alias_or_name.lower()
    for position, join in enumerate(joins, start=1):
        # The other side of the equality: the table being joined, or, when the recursive name is the one being joined, an earlier table.
        partners = {s.alias_or_name.lower() for s in (sources[:position] if join.this is reference else [join.this])} - {own}
        for part in _conjuncts(join.args.get("on")):
            if isinstance(part, exp.EQ) and isinstance(part.this, exp.Column) and isinstance(part.expression, exp.Column):
                sides = {part.this.table.lower(), part.expression.table.lower()}
                if own in sides and sides & partners:
                    break
        else:
            raise refused


def _check_step(select: exp.Select, columns: dict[str, set[str]], steps: set[str], joins: Sequence[CertifiedJoin],
                self_join_keys: Sequence[SelfJoinKey]) -> bool:
    """Check one query step's joins; True when the step joins a table to itself."""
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
    self_joined = False
    for join in select.args.get("joins") or []:
        earlier = dict(base)
        right = add(join.this)
        on, using = join.args.get("on"), join.args.get("using")
        if right is None:
            continue  # a WITH step or subquery: no certified keys to check against
        if right in earlier:
            raise QueryRejected(f"give each use of {base[right]} its own alias")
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
            if base[other] != base[right]:
                edges.append(_certified_edge(other, right, keys, base, joins))
                continue
            # A self-join: the key must hold for every row pair, so only equalities joined to the rest with AND count.
            required = keys if using else {k for part in _conjuncts(on) if isinstance(part, exp.EQ)
                                           for k in _pairs(part, None, right, earlier, base, columns).get(other, ())}
            _check_self_join(base[right], keys, required, self_join_keys)
            edges.append((other, right, None))
            self_joined = True
    if series:
        for alias, column, function in _aggregated_columns(select, base, columns):
            raise QueryRejected(
                f"{function} over {base[alias]}.{column} in a query step that also reads a generate_series or range series could count a row several times; "
                f"aggregate {base[alias]} first in a WITH step and join the result to the series")
    if not edges:
        return self_joined
    for alias, column, function in _aggregated_columns(select, base, columns):
        if _repeated(alias, edges):
            raise QueryRejected(
                f"{function} over {base[alias]}.{column} would count each {base[alias]} row once per matching row of the table it is joined to; "
                f"aggregate that table first in a WITH step and join the result")
    return self_joined


def _conjuncts(condition: exp.Expression | None):
    """The parts of a condition that are all required: split on AND, looking through brackets."""
    while isinstance(condition, exp.Paren):
        condition = condition.this
    if isinstance(condition, exp.And):
        yield from _conjuncts(condition.this)
        yield from _conjuncts(condition.expression)
    elif condition is not None:
        yield condition


def _check_self_join(table: str, keys: set[tuple[str, str]], required: set[tuple[str, str]], self_join_keys: Sequence[SelfJoinKey]) -> None:
    for key in self_join_keys:
        wanted = {(c.lower(), c.lower()) for c in key.columns}
        if key.table.lower() == table and keys == wanted and required == wanted:
            return
    shown = ", ".join(f"{table}.{a} = {table}.{b}" for a, b in sorted(keys))
    listing = "; ".join(k.describe() for k in self_join_keys) or "none"
    raise QueryRejected(f"{shown} is not a certified join of {table} to itself; certified self-join keys: {listing}")


def _check_self_joined_rows(tree: exp.Expression, selects: list[exp.Select], self_joined: set[int]) -> None:
    """Refuse a sum, average or non-distinct count over rows a self-join made, in the step that joins and in every step that reads them."""
    if not self_joined:
        return
    reading = set(self_joined)
    ctes = list(tree.find_all(exp.CTE))
    while True:
        names = {c.alias_or_name.lower() for c in ctes if any(id(s) in reading for s in c.this.find_all(exp.Select))}
        added = set()
        for select in selects:
            if id(select) in reading:
                continue
            from_ = select.args.get("from_") or select.args.get("from")
            sources = ([from_.this] if from_ is not None else []) + [j.this for j in select.args.get("joins") or []]
            for source in sources:
                if isinstance(source, exp.Table):
                    repeated = not source.args.get("db") and source.name.lower() in names
                else:
                    repeated = any(id(s) in reading for s in source.find_all(exp.Select))
                if repeated:
                    added.add(id(select))
        if not added:
            break
        reading |= added
    for select in selects:
        if id(select) in reading:
            for node in _inflatable(select):
                raise QueryRejected(f"{_function_name(node)} over a self-join would count each row several times; "
                                    f"count rows (COUNT(*)) or distinct values instead")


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
    for node in _inflatable(select):
        for column in node.find_all(exp.Column):
            alias = _owner(column, base, columns)
            if alias is not None:
                yield alias, column.name.lower(), _function_name(node)


def _function_name(node: exp.Expression) -> str:
    return (node.this if isinstance(node, exp.WithinGroup) else node).sql_name().lower()


def _inflatable(select: exp.Select):
    """The aggregates in this step (not in a nested query) whose value a repeated row would change."""
    stack: list[exp.Expression] = [e for e in select.iter_expressions() if not isinstance(e, (exp.From, exp.Join))]
    while stack:
        node = stack.pop()
        if isinstance(node, (exp.Select, exp.Subquery)):
            continue
        # `percentile_cont(0.5) WITHIN GROUP (ORDER BY x)`: the column is beside the function, not inside it.
        if (isinstance(node, exp.WithinGroup) and isinstance(node.this, _INFLATED)) or isinstance(node, _INFLATED) or (isinstance(node, exp.Count) and not isinstance(node.this, (exp.Distinct, exp.Star)) and node.this is not None):
            yield node
            continue
        stack.extend(node.iter_expressions())
