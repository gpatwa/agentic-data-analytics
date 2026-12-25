"""Join checks for model-written SQL (the standard path), stage J1 of `docs/design/ANALYTICAL_COVERAGE_DESIGN.md`.

Two tables may be joined only on a join the certified contract states, and a sum or average must not be inflated by the join:

- A cross join or a comma-separated FROM list between two tables is refused, and so is a join on anything other than a certified key. A
  many-to-many join is refused.
- A table joins itself only on a self-join key the certified contract states (for example lines that share an invoice number): the ON
  equalities must be exactly that key, joined with AND. Each row then repeats, so a sum, an average or a non-distinct count is refused in
  that step and in any later step that reads its rows. COUNT(*), a distinct count, MIN and MAX are allowed.
- WITH RECURSIVE needs a literal depth bound of at most 20 (`MAX_RECURSION_DEPTH`): a column that starts at a literal, grows on every round and is filtered with
  `depth < N`. In the recursive part, each join must match a column of the recursive name to a column of a table or WITH step with `=`,
  so that a round is not multiplied by a whole table. A key with few distinct values still multiplies rows; the query time limit covers that.
- Fan-out: when a query joins a table to another that has many rows for each of its rows, every row of the first is repeated. A sum, an
  average, a median or a non-distinct count over that table's columns, in the same query step, would count each row several times, so it is
  refused with the fix (aggregate the "many" table first in a WITH step and join the result). A distinct count, MIN and MAX are unaffected.

- Unmatched rows: a certified join is `left` unless the contract certifies it `inner`, so the certified answer keeps every A row of a join
  from A to B; those with no B row form an empty (NULL) group when the result is grouped by a column of B. Where the contract's profiled
  join evidence records such rows (orphan or null keys), an inner join to B in a step grouped by a column of B silently drops them, so it is
  refused with the fix (FROM A ... LEFT JOIN B). Without recorded evidence the guard cannot know whether any row is lost, and most such joins
  lose none, so it does not refuse; the prompt asks for the left join instead. An inner join that does not group by B's columns is left alone,
  and so is an outer join written either way round: keeping every B row instead (every day, including days with none) is a choice.
- A series (`range`, `generate_series`) joined to a table can repeat its rows too, and has no certified key, so a sum or average over a
  table's column is refused in a query step that also reads a series: aggregate the table in a WITH step and join that to the series.

- A WITH step or a subquery is traced to the base tables it reads (through nested steps), and its columns to the base columns they copy.
  A join between two sides that read the same base table, where at least one side is a WITH step or a subquery, joins that table to itself:
  it needs that table's certified self-join key, with every equality between the two sides tracing to exactly the key's columns on both
  sides, and the self-join rule on sums and averages then applies to its rows. Not a self-join: a side that has at most one row for the
  columns it is matched on with `=` joined by AND (a step grouped only by columns among them, DISTINCT over only such columns, or a single row), which
  repeats no row and pairs no two rows, for example two months' totals per city joined on the city. Inside WITH RECURSIVE, the recursive
  part's join to its own name is left to the recursion rules above.

Fan-out and certified joins between different tables are checked between base tables only. A WITH step or a subquery joined to a different
table has no certified keys and is not checked: that is how a correct query aggregates first, and it is also a way round the fan-out check,
so an answer from the standard path is still labelled not certified."""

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
    join_type: str = "left"  # the contract's certified join type: `left` keeps every left row, `inner` drops those with no match
    unmatched_rows: int = 0  # left rows with no right row (orphan or null keys), from the contract's profiled join evidence; 0 when unprofiled

    def describe(self) -> str:
        keys = " AND ".join(f"{self.left}.{a} = {self.right}.{b}" for a, b in zip(self.left_columns, self.right_columns))
        words = {"many_to_one": f"many {self.left} rows to one {self.right} row", "one_to_many": f"one {self.left} row to many {self.right} rows",
                 "one_to_one": f"one {self.left} row to one {self.right} row", "many_to_many": "many to many"}
        kept = (f"LEFT JOIN: every {self.left} row is kept, with NULLs where no {self.right} row matches" if self.join_type == "left"
                else f"INNER JOIN: {self.left} rows with no {self.right} row are left out")
        if self.join_type == "left" and self.unmatched_rows:
            kept += f"; {self.unmatched_rows} {self.left} rows have no {self.right} row"
        return f"{keys} ({words.get(self.cardinality, self.cardinality)}; {kept})"


@dataclass(frozen=True)
class SelfJoinKey:
    """Columns the certified contract allows a table to be joined to itself on, in physical names: rows that share all of them."""

    table: str
    columns: tuple[str, ...]

    def describe(self) -> str:
        keys = " AND ".join(f"a.{c} = b.{c}" for c in self.columns)
        return f"{self.table} a JOIN {self.table} b ON {keys} (count rows or distinct values; never sum or average)"


@dataclass(frozen=True)
class NamedKey:
    """A key column whose rows the certified contract names by a dimension, in physical names: `table.column` points at `names`' table, and a
    result grouped by the key should be grouped by one of `names` (for example `menu_items.restaurant_id` -> `restaurants.restaurant_name`)."""

    table: str
    column: str
    names: tuple[str, ...]  # "table.column" of the certified dimensions that name the rows the key identifies


def check_named_keys(sql: str, tables: Mapping[str, Iterable[Any]], named_keys: Sequence[NamedKey], *, dialect: str = "duckdb") -> None:
    """Raise `QueryRejected` when the result is grouped by a key column that the contract names by a dimension (owner approval
    `standard_named_key_grouping`, 2026-12-16; finding R08 of the 2026-12-12 live F1 run).

    Grouping the result by an id answers by a route the contract does not certify: `menu_items.restaurant_id` reaches restaurants through a join
    the contract refuses, and even a certified key shows ids where the contract certifies names. The fix is to group by the certified name,
    through a certified join. The result's own GROUP BY is checked (its columns, positions, aliases and GROUP BY ALL), traced through WITH steps
    and subqueries to base columns. So is a result with no GROUP BY that lists the rows of a step grouped by a key, whether or not it shows the
    key (two rows can then share a name; finding P03-2 of the 2026-12-24 live run). A WITH step may still group by a key on the way to a result
    that groups by the name, totals the step's rows into one row, or lists the rows of a table that refers to the key (each order beside its
    restaurant's total). SELECT DISTINCT over a key is grouping by it, so a result that shows a named key and is DISTINCT over it, itself or in a
    step whose rows it lists, is refused too; a DISTINCT step that only filters is not. A key that is itself a certified dimension is never
    listed. Not traced: a computed expression over a key (lower(id)), and the rows a UNION removes as duplicates; the join guard and the
    not-certified label still apply."""
    if not named_keys:
        return
    try:
        tree = sqlglot.parse_one(sql, read=dialect)
    except SqlglotError as exc:
        raise QueryRejected("query could not be parsed") from exc
    keys = {(k.table.lower(), k.column.lower()): k for k in named_keys}
    columns = {t.lower(): {str(getattr(c, "name", c)).lower() for c in cols} for t, cols in tables.items()}
    lineage = _Lineage(columns)
    for select in _result_selects(tree):
        for base in _grouped_bases(select, lineage):
            key = keys.get(base)
            if key is not None:
                raise QueryRejected(
                    f"the result is grouped by {key.table}.{key.column}, a key; the certified contract names these rows by "
                    f"{' or '.join(key.names)}: group by that name instead, reached through a certified join")
        for key in _listed_keys(select, keys, lineage):
            raise QueryRejected(
                f"the result lists rows that a step grouped by {key.table}.{key.column}, a key; the certified contract names these rows by "
                f"{' or '.join(key.names)}: group the result by that name instead, reached through a certified join")
        for key in _distinct_keys(select, keys, lineage):
            raise QueryRejected(
                f"the result shows one row per {key.table}.{key.column}, a key, through SELECT DISTINCT; the certified contract names these rows by "
                f"{' or '.join(key.names)}: group by that name instead, reached through a certified join")


def _listed_keys(select: exp.Select, keys: Mapping[tuple[str, str], NamedKey], lineage: _Lineage) -> list[NamedKey]:
    """The named keys that a SELECT with no GROUP BY lists one row per, because a step it reads was grouped by them. None when it also lists the
    rows of a base table that refers to the same named rows (orders, for a restaurant key): its rows are then that table's, not the key's."""
    if select.args.get("group") is not None:
        return []
    found, _, tables = _row_origins(select, keys, lineage, frozenset())
    referring = _referring(keys, tables)
    return [keys[base] for base in sorted(found) if keys[base].names not in referring]


def _distinct_keys(select: exp.Select, keys: Mapping[tuple[str, str], NamedKey], lineage: _Lineage) -> list[NamedKey]:
    """The named keys a SELECT shows after DISTINCT over them, in the SELECT itself or in a step whose rows it lists."""
    shown = {keys[base].names for base in _shown_bases(select, lineage) if base in keys}
    if not shown:
        return []
    _, distinct, tables = _row_origins(select, keys, lineage, frozenset())
    referring = _referring(keys, tables)
    return [keys[base] for base in sorted(distinct) if keys[base].names in shown and keys[base].names not in referring]


def _referring(keys: Mapping[tuple[str, str], NamedKey], tables: set[str]) -> set[tuple[str, ...]]:
    """The names that these base tables refer to by a key, leaving out the table that holds the names."""
    return {k.names for k in keys.values() if k.table in tables and not any(n.startswith(f"{k.table}.") for n in k.names)}


def _shown_bases(select: exp.Select, lineage: _Lineage) -> set[tuple[str, str]]:
    """The base columns a SELECT shows as they are (`*` included). A name that two sources share (JOIN ... USING) counts for both."""
    from_ = select.args.get("from_") or select.args.get("from")
    nodes = ([from_.this] if from_ is not None else []) + [j.this for j in select.args.get("joins") or []]
    sources = [(n.alias_or_name.lower(), lineage.source(n)) for n in nodes]
    bases: set[tuple[str, str]] = set()
    for projection in select.expressions:
        shown = projection.unalias()
        star = isinstance(shown, exp.Star) or (isinstance(shown, exp.Column) and isinstance(shown.this, exp.Star))
        if not star and not isinstance(shown, exp.Column):
            continue
        table = shown.table.lower() if isinstance(shown, exp.Column) else ""
        for alias, src in sources:
            if table in ("", alias):
                bases.update(b for name, b in src.columns.items() if b and (star or name == shown.name.lower()))
    return bases


def _row_origins(select: exp.Select, keys: Mapping[tuple[str, str], NamedKey], lineage: _Lineage,
                 seen: frozenset[int]) -> tuple[set[tuple[str, str]], set[tuple[str, str]], set[str]]:
    """What a SELECT's rows are rows of: the named keys a step grouped them by, those a DISTINCT was taken over, and the base tables read row by
    row. None of them once the SELECT totals its rows into one."""
    if id(select) in seen:
        return set(), set(), set()  # a recursive step reading itself
    if select.args.get("group") is not None:
        return {base for base in _grouped_bases(select, lineage) if base in keys}, set(), set()
    if any(a.find_ancestor(exp.Window, exp.Select) in (None, select) for p in select.expressions for a in p.find_all(exp.AggFunc)):
        return set(), set(), set()
    found: set[tuple[str, str]] = set()
    distinct: set[tuple[str, str]] = set()
    tables: set[str] = set()
    from_ = select.args.get("from_") or select.args.get("from")
    for node in ([from_.this] if from_ is not None else []) + [j.this for j in select.args.get("joins") or []]:
        step = lineage.definition(node)
        if step is None:
            tables |= lineage.source(node).tables
            continue
        for inner in _result_selects(step):
            inner_found, inner_distinct, inner_tables = _row_origins(inner, keys, lineage, seen | {id(select)})
            found |= inner_found
            distinct |= inner_distinct
            tables |= inner_tables
    if select.args.get("distinct") is not None:
        own = {base for base in _shown_bases(select, lineage) if base in keys}
        if own:
            return found, distinct | own, set()  # one row per key, no longer the rows of the tables it reads
    return found, distinct, tables


def _result_selects(tree: exp.Expression) -> list[exp.Select]:
    """The SELECTs whose rows are the result (both sides of a UNION)."""
    while isinstance(tree, (exp.Subquery, exp.Paren)):
        tree = tree.this
    if isinstance(tree, exp.SetOperation):
        return _result_selects(tree.this) + _result_selects(tree.expression)
    return [tree] if isinstance(tree, exp.Select) else []


def _grouped_bases(select: exp.Select, lineage: _Lineage) -> set[tuple[str, str]]:
    """The base columns a SELECT's GROUP BY reads directly: through a position, an alias, GROUP BY ALL, or a column of a table, WITH step or subquery."""
    group = select.args.get("group")
    if group is None:
        return set()
    from_ = select.args.get("from_") or select.args.get("from")
    nodes = ([from_.this] if from_ is not None else []) + [j.this for j in select.args.get("joins") or []]
    sources = [(n.alias_or_name.lower(), lineage.source(n)) for n in nodes]
    by_alias = dict(sources)
    projections = list(select.expressions)
    aliases = {p.alias.lower(): p.this for p in projections if isinstance(p, exp.Alias) and p.alias}
    grouped: list[exp.Expression] = []
    if group.args.get("all"):
        grouped += [p.unalias() for p in projections if not any(isinstance(n, exp.AggFunc) for n in p.walk())]
    for item in group.expressions:
        position = integer_literal(item)
        if position is not None:
            if 1 <= position <= len(projections):
                grouped.append(projections[position - 1].unalias())
            continue
        grouped.append(item)
    for name in ("rollup", "cube", "grouping_sets"):
        for item in group.args.get(name) or []:
            grouped.append(item)
    bases: set[tuple[str, str]] = set()
    for expression in grouped:
        for column in ([expression] if isinstance(expression, exp.Column) else list(expression.find_all(exp.Column))):
            name = column.name.lower()
            if column.table:
                found = by_alias.get(column.table.lower(), _NOTHING).columns.get(name)
                bases.update([found] if found else [])
                continue
            for _, src in sources:  # every source with the column: when two have it, both are checked
                found = src.columns.get(name)
                bases.update([found] if found else [])
            if name in aliases:  # DuckDB may read a GROUP BY name as the result's alias: check what the alias reads too
                inner = aliases[name]
                for sub in ([inner] if isinstance(inner, exp.Column) else list(inner.find_all(exp.Column))):
                    if sub is column:
                        continue
                    owner = by_alias.get(sub.table.lower(), _NOTHING) if sub.table else None
                    candidates = [owner] if owner is not None else [src for _, src in sources]
                    for src in candidates:
                        found = src.columns.get(sub.name.lower())
                        bases.update([found] if found else [])
    return bases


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
    lineage = _Lineage(columns)
    self_joined = {id(select) for select in selects if _check_step(select, columns, steps, joins, self_join_keys, lineage)}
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
                self_join_keys: Sequence[SelfJoinKey], lineage: _Lineage) -> bool:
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
    seen: list[tuple[str, _Source, bool]] = []  # every source so far: (alias, what it reads, a base table checked below)
    if from_ is not None:
        seen.append((from_.this.alias_or_name.lower(), lineage.source(from_.this), add(from_.this) is not None))
    edges: list[tuple[str, str, str | None]] = []  # (alias, alias, the alias on the "one" side, or None)
    optional: list[tuple[str, str]] = []  # (kept alias, optional alias): a certified left join with unmatched rows, written so that they drop
    self_joined = False
    for join in select.args.get("joins") or []:
        earlier = dict(base)
        right = add(join.this)
        on, using = join.args.get("on"), join.args.get("using")
        current = (join.this.alias_or_name.lower(), lineage.source(join.this), right is not None)
        for other in seen:
            if not (other[2] and current[2]) and _check_derived_self_join(other, current, seen, on, using, self_join_keys):
                self_joined = True
        seen.append(current)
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
                optional.extend(_optional_side(join, other, right, keys, base, joins))
                continue
            # A self-join: the key must hold for every row pair, so only equalities joined to the rest with AND count.
            required = keys if using else {k for part in _conjuncts(on) if isinstance(part, exp.EQ)
                                           for k in _pairs(part, None, right, earlier, base, columns).get(other, ())}
            _check_self_join(base[right], keys, required, self_join_keys)
            edges.append((other, right, None))
            self_joined = True
    if optional:
        grouped = _grouped_aliases(select, base, columns)
        for kept, dropped in optional:
            if dropped in grouped:
                raise QueryRejected(
                    f"{base[kept]} rows with no matching {base[dropped]} row must stay (the certified join is a left join), but an inner join to "
                    f"{base[dropped]} in a query grouped by its columns drops them; write FROM {base[kept]} ... LEFT JOIN {base[dropped]} ON ... "
                    f"so they show as an empty group")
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


@dataclass(frozen=True)
class _Source:
    """What a FROM or JOIN source reads: the base tables its rows come from, and, for each column it has, the base column it copies (None
    when the column is computed or its origin is unclear)."""

    tables: frozenset[str]
    columns: Mapping[str, tuple[str, str] | None]
    unique: tuple[frozenset[str], ...] = ()  # sets of its columns that no two of its rows share (the empty set: at most one row)


_NOTHING = _Source(frozenset(), {})


class _Lineage:
    """Traces sources to base tables and columns, resolving a WITH step's name to the nearest definition in scope."""

    def __init__(self, columns: dict[str, set[str]]) -> None:
        self.columns = columns
        self.memo: dict[int, _Source] = {}
        self.busy: set[int] = set()

    def source(self, node: exp.Expression) -> _Source:
        if isinstance(node, exp.Table) and isinstance(node.this, exp.Identifier):
            cte = None if node.args.get("db") else self._step_named(node)
            if cte is not None:
                if _inside(node, cte):
                    return _NOTHING  # the recursive part reading its own name: the recursion rules cover that join
                found = self._step(cte)
            elif node.name.lower() in self.columns:
                name = node.name.lower()
                found = _Source(frozenset({name}), {c: (name, c) for c in sorted(self.columns[name])})
            else:
                found = _NOTHING
        elif isinstance(node, exp.Subquery):
            found = self.query(node.this)
        else:  # a series, a table function, LATERAL or UNNEST: whatever base tables it reads, with no column traced
            found = _Source(self._tables_inside(node), {})
        return _renamed(found, node.args.get("alias"))

    def definition(self, node: exp.Expression) -> exp.Expression | None:
        """The query a source stands for: a subquery's, or a WITH step's. None for a base table, a series or a table function."""
        if isinstance(node, exp.Subquery):
            return node.this
        if isinstance(node, exp.Table) and isinstance(node.this, exp.Identifier) and not node.args.get("db"):
            cte = self._step_named(node)
            return cte.this if cte is not None else None
        return None

    def query(self, node: exp.Expression) -> _Source:
        while isinstance(node, (exp.Subquery, exp.Paren)):
            node = node.this
        if isinstance(node, exp.Select):
            return self._select(node)
        if isinstance(node, exp.SetOperation):
            left, right = self.query(node.this), self.query(node.expression)
            values = list(right.columns.values())
            traced = {name: (value if i < len(values) and values[i] == value else None) for i, (name, value) in enumerate(left.columns.items())}
            return _Source(left.tables | right.tables, traced)
        return _Source(self._tables_inside(node), {})

    def _select(self, select: exp.Select) -> _Source:
        from_ = select.args.get("from_") or select.args.get("from")
        nodes = ([from_.this] if from_ is not None else []) + [j.this for j in select.args.get("joins") or []]
        sources = [(n.alias_or_name.lower(), self.source(n)) for n in nodes]
        by_alias = dict(sources)
        traced: dict[str, tuple[str, str] | None] = {}
        for projection in select.expressions:
            if isinstance(projection, exp.Star):
                for _, src in sources:
                    for name, value in src.columns.items():
                        traced.setdefault(name, value)
            elif isinstance(projection, exp.Column) and isinstance(projection.this, exp.Star):
                for name, value in by_alias.get(projection.table.lower(), _NOTHING).columns.items():
                    traced.setdefault(name, value)
            else:
                inner = projection.unalias()
                value = None
                if isinstance(inner, exp.Column):
                    if inner.table:
                        value = by_alias.get(inner.table.lower(), _NOTHING).columns.get(inner.name.lower())
                    else:
                        owners = [src for _, src in sources if inner.name.lower() in src.columns]
                        value = owners[0].columns[inner.name.lower()] if len(owners) == 1 else None
                traced[projection.alias_or_name.lower()] = value
        return _Source(frozenset().union(*(src.tables for _, src in sources)), traced, _unique(select, list(traced)))

    def _step(self, cte: exp.CTE) -> _Source:
        key = id(cte)
        if key in self.memo:
            return self.memo[key]
        if key in self.busy:
            return _NOTHING
        self.busy.add(key)
        try:
            found = _renamed(self.query(cte.this), cte.args.get("alias"))
        finally:
            self.busy.discard(key)
        self.memo[key] = found
        return found

    def _step_named(self, table: exp.Table) -> exp.CTE | None:
        """The WITH step this name means: the nearest enclosing WITH that defines it. In a WITH that is not RECURSIVE, a step sees only the
        steps before it, and its own name inside it means the base table."""
        name = table.name.lower()
        node: exp.Expression = table
        while node.parent is not None:
            parent = node.parent
            with_ = parent.args.get("with_") or parent.args.get("with")
            if isinstance(with_, exp.With):
                ctes = list(with_.expressions)
                visible = ctes
                if not with_.args.get("recursive") and node is with_:
                    holder = next((i for i, c in enumerate(ctes) if _inside(table, c)), len(ctes))
                    visible = ctes[:holder]
                for cte in reversed(visible):
                    if cte.alias_or_name.lower() == name:
                        return cte
            node = parent
        return None

    def _tables_inside(self, node: exp.Expression) -> frozenset[str]:
        tables: set[str] = set()
        for table in node.find_all(exp.Table):
            if table is not node:
                tables |= self.source(table).tables
        return frozenset(tables)


def _unique(select: exp.Select, names: list[str]) -> tuple[frozenset[str], ...]:
    """Column sets this step returns at most one row for: its GROUP BY columns, all its columns after DISTINCT, or none at all when it
    aggregates with no GROUP BY or has LIMIT 1. Empty when a projection can return several rows per input row."""
    projections = select.expressions
    if any(isinstance(p, exp.Star) or isinstance(p.unalias(), exp.Star) or (isinstance(p, exp.Column) and isinstance(p.this, exp.Star))
           or p.find(exp.Unnest, exp.Explode) for p in projections):
        return ()
    found: list[frozenset[str]] = []
    limit = select.args.get("limit")
    if limit is not None and integer_literal(limit.expression) == 1:
        found.append(frozenset())
    group = select.args.get("group")
    aggregates = any(a.find_ancestor(exp.Window) is None for p in projections for a in p.find_all(exp.AggFunc))
    if group is not None:
        if not (group.args.get("rollup") or group.args.get("cube") or group.args.get("grouping_sets") or group.args.get("all")):
            keys = set()
            for g in group.expressions:
                position = integer_literal(g)
                if position is not None and 1 <= position <= len(projections):
                    keys.add(names[position - 1])
                    continue
                match = [names[i] for i, p in enumerate(projections) if p.unalias() == g
                         or (isinstance(g, exp.Column) and not g.table and g.name.lower() == names[i] and p.unalias() == g)]
                if not match:
                    break
                keys.add(match[0])
            else:
                found.append(frozenset(keys))
    elif aggregates:
        found.append(frozenset())
    distinct = select.args.get("distinct")
    if distinct is not None and not distinct.args.get("on"):
        found.append(frozenset(names))
    return tuple(found)


def _inside(node: exp.Expression, ancestor: exp.Expression) -> bool:
    while node is not None:
        if node is ancestor:
            return True
        node = node.parent
    return False


def _renamed(found: _Source, alias: exp.Expression | None) -> _Source:
    """Apply a column list written with an alias, `s(a, b)`, which renames the columns by position."""
    listed = [c.name.lower() for c in (alias.args.get("columns") or [])] if isinstance(alias, exp.TableAlias) else []
    if not listed:
        return found
    old = list(found.columns)
    values = list(found.columns.values())
    renamed = {o: listed[i] for i, o in enumerate(old) if i < len(listed)}
    unique = tuple(frozenset(renamed[n] for n in u) for u in found.unique if all(n in renamed for n in u))
    return _Source(found.tables, {name: values[i] if i < len(values) else None for i, name in enumerate(listed)}, unique)


def _check_derived_self_join(left: tuple[str, _Source, bool], right: tuple[str, _Source, bool], seen: list[tuple[str, _Source, bool]],
                             on: exp.Expression | None, using: list | None, self_join_keys: Sequence[SelfJoinKey]) -> bool:
    """A join where a WITH step or subquery takes part, between two sides that read the same base table, joins that table to itself: refuse
    it unless every equality between the two sides traces to that table's certified self-join key. True when it is such a self-join."""
    (left_alias, left_src, _), (right_alias, right_src, _) = left, right
    shared = left_src.tables & right_src.tables
    if not shared:
        return False
    everyone = [*seen, right]
    positions = {"left": next(i for i, item in enumerate(seen) if item is left), "right": len(seen)}

    def side(column: exp.Column) -> tuple[str, tuple[str, str] | None, str] | None:
        name = column.name.lower()
        if column.table:
            owners = [i for i, (a, _, _) in enumerate(everyone) if a == column.table.lower()]
        else:
            owners = [i for i, (_, src, _) in enumerate(everyone) if name in src.columns]
        if len(owners) != 1:
            return None
        for which, position in positions.items():
            if owners[0] == position:
                return which, everyone[position][1].columns.get(name), name
        return None

    def pair(eq: exp.Expression) -> tuple | None:
        if not (isinstance(eq, exp.EQ) and isinstance(eq.this, exp.Column) and isinstance(eq.expression, exp.Column)):
            return None
        a, b = side(eq.this), side(eq.expression)
        if a is None or b is None or a[0] == b[0]:
            return None
        return ((a[1], a[2]), (b[1], b[2])) if a[0] == "left" else ((b[1], b[2]), (a[1], a[2]))

    if using:
        names = [ident.name.lower() for ident in using]
        found = {((left_src.columns.get(n), n), (right_src.columns.get(n), n)) for n in names}
        matched = found
    else:
        found = {p for eq in (on.find_all(exp.EQ) if on is not None else ()) if (p := pair(eq)) is not None}
        matched = {p for part in _conjuncts(on) if (p := pair(part)) is not None}
    # A side with at most one row for the columns it is matched on, with = joined by AND (a step grouped by them, or one row), repeats no
    # row of the other side and pairs no two of its rows: that is how a correct query aggregates first, for example two months' totals per
    # city joined on the city.
    for which, src in ((0, left_src), (1, right_src)):
        names_matched = {p[which][1] for p in matched}
        if any(u <= names_matched for u in src.unique):
            return False
    traced = {(a[0], b[0]) for a, b in found}
    required = {(a[0], b[0]) for a, b in matched}
    for key in self_join_keys:
        table = key.table.lower()
        wanted = {((table, c.lower()), (table, c.lower())) for c in key.columns}
        if table in shared and traced == wanted and required == wanted:
            return True
    listing = "; ".join(k.describe() for k in self_join_keys) or "none"
    raise QueryRejected(
        f"joining {right_alias} to {left_alias} joins {', '.join(sorted(shared))} to itself through a WITH step or subquery, and that is not a "
        f"certified join of {', '.join(sorted(shared))} to itself; join on exactly a certified self-join key; certified self-join keys: {listing}")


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


def _optional_side(join: exp.Join, other: str, right: str, keys: set[tuple[str, str]], base: dict[str, str],
                   joins: Sequence[CertifiedJoin]) -> list[tuple[str, str]]:
    """For a certified left join with recorded unmatched rows, written as a plain (inner) join, which drops them: [(kept alias, optional
    alias)], else []. `right` is the table this JOIN brings in and `other` the earlier one. An outer join (LEFT, RIGHT or FULL) is a choice of
    which rows to keep, for example every calendar day including days with none, so it is left alone."""
    if (join.side or "").strip() or (join.kind or "").upper() not in ("", "INNER"):
        return []
    t_other, t_right = base[other], base[right]
    for j in joins:
        if j.join_type != "left" or not j.unmatched_rows:
            continue
        if j.left == t_other and j.right == t_right and keys == set(zip(j.left_columns, j.right_columns)):
            return [(other, right)]
        if j.left == t_right and j.right == t_other and keys == {(b, a) for a, b in zip(j.left_columns, j.right_columns)}:
            return [(right, other)]
    return []


def _grouped_aliases(select: exp.Select, base: dict[str, str], columns: dict[str, set[str]]) -> set[str]:
    """The base-table aliases whose columns this step groups by (a GROUP BY expression, or a SELECT position it names)."""
    group = select.args.get("group")
    if group is None:
        return set()
    found: set[str] = set()
    for expression in group.expressions:
        position = integer_literal(expression)
        if position is not None and 1 <= position <= len(select.expressions):
            expression = select.expressions[position - 1]
        for column in expression.find_all(exp.Column):
            if column.table:
                found.add(column.table.lower())
                continue
            projected = next((p.unalias() for p in select.expressions if p.alias_or_name.lower() == column.name.lower() and isinstance(p, exp.Alias)), None)
            for inner in (projected.find_all(exp.Column) if projected is not None else (column,)):
                owner = _owner(inner, base, columns)
                if owner is not None:
                    found.add(owner)
    return found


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
