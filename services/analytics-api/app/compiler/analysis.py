"""Analysis operators: one calculation over the grouped result of an ordinary compiled query.

The intent without its `analysis` is compiled exactly as any other (same joins, filters, policy filters and refusals) and becomes the first
`WITH` block, `ada_base`, with columns `dimension_i` and `metric_i`. The operator reads only that block:

    WITH ada_base AS (<the ordinary query, no ORDER BY or LIMIT>)
    SELECT <columns>, <window expression> AS analysis_0
    FROM ada_base
    ORDER BY .. LIMIT ..

So an operator can never reach a column the ordinary query could not, and the sort and limit apply to its result, after the window has seen
every group. Columns an operator adds are named `analysis_i`.

A deployment's minimum group size is applied inside `ada_base`. Operators whose number depends on every group being there (a share, a running
total) are refused with one, because a suppressed group would silently change it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.compiler.postgres import CompilationError, CompiledQuery, PostgreSQLCompiler
from packages.platform_contracts.analytics_intent import AnalyticalIntent, IntentAnalysis
from packages.platform_contracts.semantic import SemanticContract

_COMPARISONS = {"equals": "=", "not_equals": "!=", "greater_than": ">", "greater_than_or_equal": ">=", "less_than": "<", "less_than_or_equal": "<="}
_ADDITIVE = ("sum", "count")
_WORKS_WITH_MIN_COHORT = ("having", "top_n_within", "rank")


@dataclass
class _Query:
    """What an operator works with. `columns` maps (kind, semantic id) to the output column, for the intent's sort."""

    intent: AnalyticalIntent
    contract: SemanticContract
    parameters: dict[str, Any]
    columns: dict[tuple[str, str], str] = field(default_factory=dict)

    @property
    def analysis(self) -> IntentAnalysis:
        return self.intent.analysis

    @property
    def dimensions(self) -> list[str]:
        return [f"dimension_{i}" for i in range(len(self.intent.group_by))]

    @property
    def base_columns(self) -> list[str]:
        return [*self.dimensions, *(f"metric_{i}" for i in range(len(self.intent.metrics)))]

    @property
    def metric(self) -> str:
        return self.columns[("metric", self.analysis.metric_id)]

    def dimension(self, dimension_id: str | None) -> str | None:
        return self.columns[("dimension", dimension_id)] if dimension_id else None

    def bind(self, value: Any) -> str:
        key = f"p{len(self.parameters)}"
        self.parameters[key] = value
        return f":{key}"


@dataclass(frozen=True)
class _Shape:
    select: list[str]  # the final SELECT, from its first line to its last clause before ORDER BY
    order: list[str]  # the order when the intent asks for none, and the tie-break after the one it does ask for
    blocks: list[tuple[str, list[str]]] = field(default_factory=list)  # further WITH blocks after ada_base


def compile_analysis(compiler: PostgreSQLCompiler, intent: AnalyticalIntent, contract: SemanticContract, policy_values: dict[str, Any] | None) -> CompiledQuery:
    operator = intent.analysis.operator
    if compiler.min_cohort and operator not in _WORKS_WITH_MIN_COHORT:
        raise CompilationError(f"{operator} is not supported with a minimum group size", code="analysis_unsupported")
    base = compiler._compile(intent.model_copy(update={"analysis": None, "sort": [], "limit": 1}), contract, policy_values)
    query = _Query(intent, contract, dict(base.parameters))
    query.columns = {("dimension", g.dimension_id): f"dimension_{i}" for i, g in enumerate(intent.group_by)}
    query.columns.update({("metric", m.metric_id): f"metric_{i}" for i, m in enumerate(intent.metrics)})
    shape = _OPERATORS[operator](query)

    blocks = [("ada_base", [base.sql.removesuffix("\nLIMIT 1")]), *shape.blocks]
    sql = ["WITH " + ",\n".join(f"{name} AS (\n" + "\n".join(lines) + "\n)" for name, lines in blocks), *shape.select]
    order, ordered = [], set()
    for sort in intent.sort:
        column = query.columns.get((sort.target_kind, sort.target_id))
        if column is None:
            raise CompilationError(f"{operator} does not return {sort.target_id}, so it cannot be sorted by it", code="analysis_unsupported")
        order.append(f"{column} {sort.direction.upper()} NULLS LAST")
        ordered.add(column)
    order += [f"{column} ASC NULLS LAST" for column in shape.order if column not in ordered]
    if order:
        sql.append(f"ORDER BY {', '.join(order)}")
    sql.append(f"LIMIT {intent.limit}")
    return CompiledQuery(
        sql="\n".join(sql),
        parameters=query.parameters,
        applied_filter_ids=base.applied_filter_ids,
        dialect=base.dialect,
        applied_join_ids=base.applied_join_ids,
    )


def _having(q: _Query) -> _Shape:
    condition = f"{q.metric} {_COMPARISONS[q.analysis.comparison]} {q.bind(q.analysis.value)}"
    return _Shape([f"SELECT {', '.join(q.base_columns)}", "FROM ada_base", f"WHERE {condition}"], q.dimensions)


def _window_rank(q: _Query) -> str:
    partition = q.dimension(q.analysis.partition_dimension_id)
    over = f"PARTITION BY {partition} " if partition else ""
    return f"RANK() OVER ({over}ORDER BY {q.metric} {(q.analysis.direction or 'desc').upper()} NULLS LAST) AS analysis_0"


def _rank_order(q: _Query) -> list[str]:
    partition = q.dimension(q.analysis.partition_dimension_id)
    return [*([partition] if partition else []), "analysis_0", *(d for d in q.dimensions if d != partition)]


def _rank(q: _Query) -> _Shape:
    return _Shape([f"SELECT {', '.join([*q.base_columns, _window_rank(q)])}", "FROM ada_base"], _rank_order(q))


def _top_n_within(q: _Query) -> _Shape:
    # A group with no value (an empty sum) is not "top" of anything, so it is left out before ranking.
    ranked = [f"SELECT {', '.join([*q.base_columns, _window_rank(q)])}", "FROM ada_base", f"WHERE {q.metric} IS NOT NULL"]
    select = [f"SELECT {', '.join([*q.base_columns, 'analysis_0'])}", "FROM ada_ranked", f"WHERE analysis_0 <= {int(q.analysis.n)}"]
    return _Shape(select, _rank_order(q), [("ada_ranked", ranked)])


def _additive(q: _Query) -> None:
    aggregation = next(m.aggregation for m in q.contract.metrics if m.id == q.analysis.metric_id)
    if aggregation not in _ADDITIVE:
        raise CompilationError(f"{q.analysis.operator} adds groups together, which is only meaningful for a sum or a count, not {aggregation}", code="analysis_unsupported")


def _share_of_total(q: _Query) -> _Shape:
    _additive(q)
    partition = q.dimension(q.analysis.partition_dimension_id)
    over = f"PARTITION BY {partition}" if partition else ""
    # NULLIF: a partition that totals zero has no shares, not an error.
    share = f"{q.metric} * 1.0 / NULLIF(SUM({q.metric}) OVER ({over}), 0) AS analysis_0"
    return _Shape([f"SELECT {', '.join([*q.base_columns, share])}", "FROM ada_base"], q.dimensions)


def _running_total(q: _Query) -> _Shape:
    _additive(q)
    along = q.dimension(q.analysis.order_dimension_id)
    others = [d for d in q.dimensions if d != along]
    over = f"PARTITION BY {', '.join(others)} " if others else ""
    total = f"SUM({q.metric}) OVER ({over}ORDER BY {along} ASC NULLS LAST ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS analysis_0"
    return _Shape([f"SELECT {', '.join([*q.base_columns, total])}", "FROM ada_base"], [*others, along])


_OPERATORS = {
    "having": _having,
    "rank": _rank,
    "top_n_within": _top_n_within,
    "share_of_total": _share_of_total,
    "running_total": _running_total,
}
