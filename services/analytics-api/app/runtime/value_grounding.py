"""Filter values in model-written SQL must be values the column really holds (WP-A2, gap G3).

A query that filters `status = 'Finished'` when the data says 'Completed' runs and returns a confident zero. A certified contract lists the
exact stored values of some low-cardinality text columns (`known_values`, profiled at certification). A comparison of such a column with a
string literal (`=`, `<>`, `IN`, `NOT IN`; case-sensitive) that names any other value is refused with the closest real values, and the
correction loop hands that to the model.

Not checked: `LIKE` and `ILIKE`, ordering comparisons, a column wrapped in a function, and a name the query itself gives to a new
expression. The lists are as old as the certification: a value that arrived since then is refused until the contract is profiled again.
Values of restricted and confidential columns are never listed, so they can appear in no message."""

from __future__ import annotations

import difflib
from collections.abc import Iterable, Mapping
from typing import Any

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

from app.execution.gateway import QueryRejected

_SHOWN = 5


def certified_known_values(contracts: Iterable[Any]) -> dict[str, tuple[str, ...]]:
    """{physical column name (lower case): its listed values}. SQL names a column without saying which contract field it is, so a name is
    checked only when every field with that name is open (not restricted or confidential) and has a list; their values are combined."""
    values: dict[str, set[str]] = {}
    unchecked: set[str] = set()
    for document in contracts:
        if document.lifecycle != "certified":
            raise ValueError("known values are only taken from a certified contract")
        for f in document.contract.fields:
            name = f.physical_name.lower()
            if f.classification in ("restricted", "confidential") or not f.known_values:
                unchecked.add(name)
            else:
                values.setdefault(name, set()).update(f.known_values)
    return {name: tuple(sorted(found)) for name, found in sorted(values.items()) if name not in unchecked}


def check_values(sql: str, known: Mapping[str, tuple[str, ...]], *, dialect: str = "duckdb") -> None:
    """Raise `QueryRejected` when the query compares a listed column with a string that is not one of its values."""
    if not known:
        return
    try:
        tree = sqlglot.parse_one(sql, read=dialect)
    except SqlglotError as exc:
        raise QueryRejected("query could not be parsed") from exc
    # A name the query gives to something else (`CASE ... END AS country`) is no longer the stored column.
    renamed = {a.alias.lower() for a in tree.find_all(exp.Alias) if not (isinstance(a.this, exp.Column) and a.this.name.lower() == a.alias.lower())}
    for node in tree.find_all(exp.EQ, exp.NEQ, exp.In):
        if isinstance(node, exp.In):
            column, others = node.this, node.expressions
        else:
            column, other = (node.this, node.expression) if isinstance(node.this, exp.Column) else (node.expression, node.this)
            others = [other]
        if not isinstance(column, exp.Column):
            continue
        name = column.name.lower()
        if name not in known or name in renamed:
            continue
        for literal in others:
            if isinstance(literal, exp.Literal) and literal.is_string and literal.this not in known[name]:
                raise QueryRejected(f"{name} has no value {_quote(literal.this[:120])}; the closest values it holds are {_closest(literal.this, known[name])}")


def _closest(wanted: str, values: tuple[str, ...]) -> str:
    """Up to five values, nearest first. Compared without case, so 'united kingdom' finds 'United Kingdom'; a value whose initials were
    asked for ('UK') comes first, since the letters alone are too few to match it."""
    folded = wanted.casefold()
    by_folded = {v.casefold(): v for v in values}
    initials = [v for v in values if len(v.split()) > 1 and "".join(word[0] for word in v.split()).casefold() == folded]
    near = [by_folded[v] for v in difflib.get_close_matches(folded, list(by_folded), n=_SHOWN, cutoff=0.4)]
    found = list(dict.fromkeys([*initials, *near]))[:_SHOWN] or list(values[:_SHOWN])
    return ", ".join(_quote(v) for v in found)


def _quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"
