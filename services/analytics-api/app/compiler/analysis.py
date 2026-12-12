"""Analysis operators: one calculation over the grouped result of an ordinary compiled query.

The intent without its `analysis` is compiled exactly as any other (same joins, filters, policy filters and refusals) and becomes the first
`WITH` block, `ada_base`, with columns `dimension_i` and `metric_i`. The operator reads only that block:

    WITH ada_base AS (<the ordinary query, no ORDER BY or LIMIT>)
    SELECT <columns>, <window expression> AS analysis_0
    FROM ada_base
    ORDER BY .. LIMIT ..

So an operator can never reach a column the ordinary query could not, and the sort and limit apply to its result, after the window has seen
every group. Columns an operator adds are named `analysis_i`.

`state_transition` is the exception: it reads two tables entity by entity, so it has its own blocks (`_state_transition`) built from the same
certified filters.

Restricted ids (policy P1, `app/compiler/restricted_keys.py`): the entity of `consecutive_periods` or `cohort_retention` may be a restricted id. It is
grouped by inside `ada_base` and never returned: `consecutive_periods` then gives how many people had a run, not who, and every output group carries
the hidden count of its people, so the executor can leave out a group of fewer than ten. An operator over a per-person metric whose entity is
restricted is refused, since the count could not follow the value through the operator.

A deployment's minimum group size is applied inside `ada_base`. Operators whose number depends on every group being there (a share, a running
total, a change, a run of periods) are refused with one, because a suppressed group would silently change it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.compiler.postgres import (
    CompilationError,
    CompiledQuery,
    PostgreSQLCompiler,
    _check_access,
    _column,
    _required_filters,
    _where_clause,
)
from app.compiler.restricted_keys import (
    PARTITION_KEY_OPERATORS,
    is_restricted_dimension,
    people_count,
    restricted_field_ids,
)
from packages.platform_contracts.analytics_intent import AnalyticalIntent, IntentAnalysis
from packages.platform_contracts.semantic import SemanticContract

_COMPARISONS = {"equals": "=", "not_equals": "!=", "greater_than": ">", "greater_than_or_equal": ">=", "less_than": "<", "less_than_or_equal": "<="}
_ADDITIVE = ("sum", "count")
_WORKS_WITH_MIN_COHORT = ("having", "top_n_within", "rank")
_ONE_PERIOD = {"day": "1 day", "week": "7 day", "month": "1 month", "quarter": "3 month", "year": "1 year"}


@dataclass
class _Query:
    """What an operator works with. `columns` maps (kind, semantic id) to the output column, for the intent's sort."""

    intent: AnalyticalIntent
    contract: SemanticContract
    parameters: dict[str, Any]
    compiler: PostgreSQLCompiler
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
    def hidden_entity(self) -> bool:
        """Whether the operator's entity is a restricted id, which it may group by but never return."""
        return is_restricted_dimension(self.contract, self.analysis.entity_dimension_id)

    @property
    def metric(self) -> str:
        return self.columns[("metric", self.analysis.metric_id)]

    def dimension(self, dimension_id: str | None) -> str | None:
        return self.columns[("dimension", dimension_id)] if dimension_id else None

    def others(self, column: str) -> list[str]:
        """The groupings apart from `column`."""
        return [d for d in self.dimensions if d != column]

    def one_period_before(self, column: str) -> str:
        grain = next(g.time_granularity for g in self.intent.group_by if g.dimension_id == self.analysis.order_dimension_id)
        return f"{column} - INTERVAL '{_ONE_PERIOD[grain]}'"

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
    if operator == "state_transition":
        return _state_transition(compiler, intent, contract, policy_values or {})
    restricted = restricted_field_ids(contract)
    metrics = {m.id: m for m in contract.metrics}
    if any(metrics[m.metric_id].per_entity and metrics[m.metric_id].per_entity.entity_field_id in restricted for m in intent.metrics):
        raise CompilationError("an analysis over a per-person metric whose person is a restricted id is not supported", code="restricted_field")
    hidden = operator in PARTITION_KEY_OPERATORS and is_restricted_dimension(contract, intent.analysis.entity_dimension_id)
    partition_keys = frozenset({intent.analysis.entity_dimension_id}) if hidden else frozenset()
    base = compiler._compile(intent.model_copy(update={"analysis": None, "sort": [], "limit": 1}), contract, policy_values, partition_keys=partition_keys)
    query = _Query(intent, contract, dict(base.parameters), compiler)
    query.columns = {("dimension", g.dimension_id): f"dimension_{i}" for i, g in enumerate(intent.group_by)}
    query.columns.update({("metric", m.metric_id): f"metric_{i}" for i, m in enumerate(intent.metrics)})
    shape = _OPERATORS[operator](query)

    blocks = [("ada_base", [base.sql.removesuffix("\nLIMIT 1")]), *shape.blocks]
    sql = [_with(blocks), *shape.select]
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


def _with(blocks: list[tuple[str, list[str]]]) -> str:
    return "WITH " + ",\n".join(f"{name} AS (\n" + "\n".join(lines) + "\n)" for name, lines in blocks)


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
    others = q.others(along)
    over = f"PARTITION BY {', '.join(others)} " if others else ""
    total = f"SUM({q.metric}) OVER ({over}ORDER BY {along} ASC NULLS LAST ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS analysis_0"
    return _Shape([f"SELECT {', '.join([*q.base_columns, total])}", "FROM ada_base"], [*others, along])


def _change_vs_previous(q: _Query) -> _Shape:
    metric = next(m for m in q.contract.metrics if m.id == q.analysis.metric_id)
    rule = metric.change_rule
    if rule is None:
        raise CompilationError(f"metric {metric.id} states no certified rule for a change against the previous period", code="analysis_unsupported")
    period = q.dimension(q.analysis.order_dimension_id)
    others = q.others(period)
    partition = f"PARTITION BY {', '.join(others)} " if others else ""
    window = f"({partition}ORDER BY {period} ASC)"
    lagged = [
        f"SELECT {', '.join(q.base_columns)}, LAG({q.metric}) OVER {window} AS ada_previous, LAG({period}) OVER {window} AS ada_previous_period",
        "FROM ada_base",
        f"WHERE {period} IS NOT NULL",  # rows with no date are in no period, so they are neither a period nor a "previous" one
    ]
    previous = "ada_previous"
    if rule.previous == "calendar_period":
        previous = f"CASE WHEN ada_previous_period = {q.one_period_before(period)} THEN ada_previous END"
    columns = [*q.base_columns, "analysis_0", f"{q.metric} - analysis_0 AS analysis_1", f"({q.metric} - analysis_0) * 1.0 / NULLIF(analysis_0, 0) AS analysis_2"]
    if rule.on_zero == "not_applicable":
        columns.append("CASE WHEN analysis_0 = 0 THEN 'n/a' END AS analysis_3")
    compared = [f"SELECT {', '.join(q.base_columns)}, {previous} AS analysis_0", "FROM ada_lagged"]
    return _Shape([f"SELECT {', '.join(columns)}", "FROM ada_compared"], [*others, period], [("ada_lagged", lagged), ("ada_compared", compared)])


def _compare_snapshots(q: _Query) -> _Shape:
    period = q.dimension(q.analysis.order_dimension_id)
    others = q.others(period)
    grain = next(g.time_granularity for g in q.intent.group_by if g.dimension_id == q.analysis.order_dimension_id)
    blocks = []
    for name, moment in (("ada_first", q.analysis.first_period), ("ada_second", q.analysis.second_period)):
        wanted = q.compiler.sql_dialect.date_trunc(grain, f"CAST({q.bind(moment)} AS TIMESTAMP)")
        columns = [*others, f"{q.metric} AS ada_value", "1 AS ada_present"]
        blocks.append((name, [f"SELECT {', '.join(columns)}", "FROM ada_base", f"WHERE {period} = {wanted}"]))
    if others:
        keys = [f"SELECT {', '.join(others)} FROM ada_first", "UNION", f"SELECT {', '.join(others)} FROM ada_second"]
    else:
        keys = ["SELECT 1 AS ada_all"]
    blocks.append(("ada_keys", keys))

    def match(side: str) -> str:
        return " AND ".join(f"{side}.{c} IS NOT DISTINCT FROM k.{c}" for c in others) or "1 = 1"

    status = (
        "CASE WHEN a.ada_present IS NULL AND b.ada_present IS NULL THEN 'in_neither' WHEN a.ada_present IS NULL THEN 'added' "
        "WHEN b.ada_present IS NULL THEN 'removed' WHEN a.ada_value IS NOT DISTINCT FROM b.ada_value THEN 'unchanged' ELSE 'changed' END"
    )
    columns = [*(f"k.{c} AS {c}" for c in others), "a.ada_value AS analysis_0", "b.ada_value AS analysis_1", "b.ada_value - a.ada_value AS analysis_2", f"{status} AS analysis_3"]
    select = [f"SELECT {', '.join(columns)}", "FROM ada_keys AS k", f"LEFT JOIN ada_first AS a ON {match('a')}", f"LEFT JOIN ada_second AS b ON {match('b')}"]
    del q.columns[("dimension", q.analysis.order_dimension_id)], q.columns[("metric", q.analysis.metric_id)]  # not in the result, so not sortable
    return _Shape(select, others, blocks)


def _consecutive_periods(q: _Query) -> _Shape:
    period = q.dimension(q.analysis.order_dimension_id)
    entity = q.dimension(q.analysis.entity_dimension_id)
    keys = q.others(period)
    partition = f"PARTITION BY {', '.join(keys)} ORDER BY {period} ASC"
    # `ada_base` has one row per entity and period, so repeated events in a period are already one.
    flagged = [
        f"SELECT {', '.join([*keys, period])}, CASE WHEN LAG({period}) OVER ({partition}) = {q.one_period_before(period)} THEN 0 ELSE 1 END AS ada_starts",
        "FROM ada_base",
        f"WHERE {period} IS NOT NULL AND {entity} IS NOT NULL",
    ]
    numbered = [f"SELECT {', '.join([*keys, period])}, SUM(ada_starts) OVER ({partition} ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS ada_run", "FROM ada_flagged"]
    if q.hidden_entity:
        return _people_with_a_run(q, period, entity, [("ada_flagged", flagged), ("ada_numbered", numbered)])
    select = [
        f"SELECT {', '.join(keys)}, MIN({period}) AS analysis_0, MAX({period}) AS analysis_1, COUNT(*) AS analysis_2",
        "FROM ada_numbered",
        f"GROUP BY {', '.join(keys)}, ada_run",
        f"HAVING COUNT(*) >= {int(q.analysis.min_run)}",
    ]
    q.columns = {key: column for key, column in q.columns.items() if key[0] == "dimension" and column != period}
    return _Shape(select, [*keys, "analysis_0"], [("ada_flagged", flagged), ("ada_numbered", numbered)])


def _people_with_a_run(q: _Query, period: str, entity: str, blocks: list[tuple[str, list[str]]]) -> _Shape:
    """`consecutive_periods` over a restricted entity: for each group of the other groupings, how many people had at least one run of `min_run`
    periods, never who. The hidden count follows the number shown (owner's decision `streak_floor_reading_b`, 2026-12-12): the people with a run, so
    a count of 1 to 9 is left out; a count of 0 is shown only when the group itself, everyone in it with a row in a period, has at least the minimum."""
    outer = [c for c in q.others(period) if c != entity]
    by = f"GROUP BY {', '.join(outer)}" if outer else ""
    blocks = [
        *blocks,
        ("ada_runs", [f"SELECT {', '.join([*outer, entity])}", "FROM ada_numbered", f"GROUP BY {', '.join([*outer, entity, 'ada_run'])}",
                      f"HAVING COUNT(*) >= {int(q.analysis.min_run)}"]),
        ("ada_group", [f"SELECT {', '.join([*outer, people_count(entity)])}", "FROM ada_base", f"WHERE {period} IS NOT NULL AND {entity} IS NOT NULL", by]),
        ("ada_counted", [f"SELECT {', '.join([*outer, f'COUNT(DISTINCT {entity}) AS ada_count'])}", "FROM ada_runs", by]),
    ]
    match = " AND ".join(f"c.{c} IS NOT DISTINCT FROM g.{c}" for c in outer) or "1 = 1"
    select = [f"SELECT {', '.join([*(f'g.{c} AS {c}' for c in outer), 'COALESCE(c.ada_count, 0) AS analysis_0', _STREAK_PEOPLE])}",
              "FROM ada_group AS g", f"LEFT JOIN ada_counted AS c ON {match}"]
    q.columns = {key: column for key, column in q.columns.items() if key[0] == "dimension" and column in outer}
    return _Shape(select, outer, [(name, [line for line in lines if line]) for name, lines in blocks])


# The streakers when there are any, else the whole group: `suppress_small_groups` then drops 1 to 9 streakers, and a 0 from a group of under 10.
_STREAK_PEOPLE = "CASE WHEN COALESCE(c.ada_count, 0) = 0 THEN g.ada_people ELSE c.ada_count END AS ada_people"

_PERIOD_PARTS = {"year": (("YEAR", 1),), "quarter": (("YEAR", 4), ("QUARTER", 1)), "month": (("YEAR", 12), ("MONTH", 1))}


def _cohort_retention(q: _Query) -> _Shape:
    """Each entity's cohort is its first period with a row, within each group of the other groupings; for every cohort and offset (whole periods
    after the cohort, 0 being the cohort itself) the share of the cohort with a row in that period. An offset in which nobody was active has no row."""
    period = q.dimension(q.analysis.order_dimension_id)
    entity = q.dimension(q.analysis.entity_dimension_id)
    outer = [c for c in q.others(period) if c != entity]
    grain = next(g.time_granularity for g in q.intent.group_by if g.dimension_id == q.analysis.order_dimension_id)
    if grain not in _PERIOD_PARTS:
        raise CompilationError("cohort retention counts whole months, quarters or years", code="analysis_unsupported")
    offset = " + ".join(f"(EXTRACT({part} FROM a.{period}) - EXTRACT({part} FROM c.ada_cohort)) * {scale}" for part, scale in _PERIOD_PARTS[grain])
    same = " AND ".join([f"a.{entity} = c.{entity}", *(f"a.{c} IS NOT DISTINCT FROM c.{c}" for c in outer)])
    sized = " AND ".join(["s.ada_cohort = r.ada_cohort", *(f"s.{c} IS NOT DISTINCT FROM r.{c}" for c in outer)])
    outer_c = [f"c.{c}" for c in outer]
    blocks = [
        ("ada_active", [f"SELECT DISTINCT {', '.join([*outer, entity, period])}", "FROM ada_base", f"WHERE {period} IS NOT NULL AND {entity} IS NOT NULL"]),
        ("ada_cohorts", [f"SELECT {', '.join([*outer, entity])}, MIN({period}) AS ada_cohort", "FROM ada_active", f"GROUP BY {', '.join([*outer, entity])}"]),
        ("ada_sizes", [f"SELECT {', '.join([*outer, 'ada_cohort', f'COUNT(DISTINCT {entity}) AS ada_size'])}", "FROM ada_cohorts",
                       f"GROUP BY {', '.join([*outer, 'ada_cohort'])}"]),
        ("ada_retained", [
            f"SELECT {', '.join([*outer_c, 'c.ada_cohort AS ada_cohort', f'CAST({offset} AS INTEGER) AS ada_offset', f'COUNT(DISTINCT a.{entity}) AS ada_count'])}",
            "FROM ada_active AS a", f"JOIN ada_cohorts AS c ON {same}",
            f"GROUP BY {', '.join([*outer_c, 'c.ada_cohort', f'CAST({offset} AS INTEGER)'])}",
        ]),
    ]
    columns = [*(f"r.{c} AS {c}" for c in outer), "r.ada_cohort AS analysis_0", "r.ada_offset AS analysis_1", "r.ada_count * 1.0 / s.ada_size AS analysis_2"]
    if q.hidden_entity:
        # The people the cell's share describes: those retained (never more than the cohort, so a cohort under the minimum loses every cell). Hidden,
        # and a cell with fewer retained than the minimum is left out even though only the share is shown (`streak_floor_reading_b`, 2026-12-12).
        columns.append("r.ada_count AS ada_people")
    select = [f"SELECT {', '.join(columns)}", "FROM ada_retained AS r", f"JOIN ada_sizes AS s ON {sized}"]
    q.columns = {key: column for key, column in q.columns.items() if key[0] == "dimension" and column in outer}
    return _Shape(select, [*outer, "analysis_0", "analysis_1"], blocks)


def _state_transition(compiler: PostgreSQLCompiler, intent: AnalyticalIntent, contract: SemanticContract, policy_values: dict[str, Any]) -> CompiledQuery:
    """The state before (one row per entity), the entities with an event, and both lists put side by side: a full outer join written as a union of the
    entities and two left joins, which every dialect here can run."""
    d = compiler.sql_dialect
    rule = next(t for t in contract.state_transitions if t.id == intent.analysis.transition_id)
    fields = {f.id: f for f in contract.fields}
    datasets = {item.id: item for item in contract.datasets}
    before, state, entity = (fields[i] for i in (rule.previous_entity_field_id, rule.previous_state_field_id, rule.event_entity_field_id))
    metric = next(m for m in contract.metrics if m.id == intent.metrics[0].metric_id)
    if metric.aggregation != "count_distinct" or metric.measure_field_id != entity.id or intent.dataset_id != entity.dataset_id:
        raise CompilationError("a state transition is asked with the distinct count of the entities that have its events", code="analysis_unsupported")
    if "restricted" in {before.classification, state.classification, entity.classification}:
        raise CompilationError("a restricted field cannot be used to follow entities", code="restricted_field")
    if intent.sort:
        raise CompilationError("a state transition is returned in the order of its states", code="analysis_unsupported")
    _check_access(intent, contract, [], set(), compiler.min_cohort)
    # The state table is not named by the intent, so the policy check upstream never saw it.
    unseen = {before.dataset_id, *(f.id for f in contract.fields if f.dataset_id == before.dataset_id)}
    unseen |= {x.id for x in [*contract.dimensions, *contract.entities] if x.dataset_id == before.dataset_id}
    if before.dataset_id != entity.dataset_id and any(unseen.intersection(p.target_ids) for p in contract.policies):
        raise CompilationError("a policy covers the state table, which the policy check did not see", code="policy_on_joined_data")

    parameters: dict[str, Any] = {}

    def bind(value: Any) -> str:
        key = f"p{len(parameters)}"
        parameters[key] = value
        return f":{key}"

    required = _required_filters(intent, contract)
    dimensions = {x.id: x for x in contract.dimensions}
    where = _where_clause(intent, fields, dimensions, {entity.dataset_id: "d0"}, required, policy_values, parameters, d)
    key, old_key, old_state = _column(entity, d), _column(before, d), _column(state, d)
    blocks = [
        ("ada_before", [
            # An entity listed twice with two states is not given either one.
            f"SELECT {old_key} AS ada_entity, CASE WHEN COUNT(DISTINCT {old_state}) > 1 THEN 'conflicting states' "
            f"ELSE COALESCE(MIN({old_state}), 'no state') END AS ada_state",
            f"FROM {d.quote_dataset(datasets[before.dataset_id].physical_name)} AS d0",
            f"WHERE {old_key} IS NOT NULL",
            "GROUP BY 1",
        ]),
        ("ada_events", [
            f"SELECT DISTINCT {key} AS ada_entity",
            f"FROM {d.quote_dataset(datasets[entity.dataset_id].physical_name)} AS d0",
            f"WHERE {' AND '.join([*where, f'{key} IS NOT NULL'])}",
        ]),
        ("ada_everyone", ["SELECT ada_entity FROM ada_before", "UNION", "SELECT ada_entity FROM ada_events"]),
        ("ada_seen", [
            "SELECT b.ada_state AS ada_from, CASE WHEN e.ada_entity IS NULL THEN 0 ELSE 1 END AS ada_active",
            "FROM ada_everyone AS x",
            "LEFT JOIN ada_before AS b ON b.ada_entity = x.ada_entity",
            "LEFT JOIN ada_events AS e ON e.ada_entity = x.ada_entity",
        ]),
    ]
    cases = []
    for line in rule.transitions:
        was = "ada_from IS NULL" if line.from_state is None else f"ada_from = {bind(line.from_state)}"
        cases.append(f"WHEN {was} AND ada_active = {int(line.active)} THEN {bind(line.to_state)}")
    blocks.append(("ada_moved", [f"SELECT ada_from, CASE {' '.join(cases)} END AS ada_to", "FROM ada_seen"]))
    sql = [
        _with(blocks),
        "SELECT ada_from AS analysis_0, ada_to AS analysis_1, COUNT(*) AS analysis_2",
        "FROM ada_moved",
        "GROUP BY ada_from, ada_to",
        "ORDER BY analysis_0 ASC NULLS LAST, analysis_1 ASC NULLS LAST",
        f"LIMIT {intent.limit}",
    ]
    return CompiledQuery(sql="\n".join(sql), parameters=parameters, applied_filter_ids=tuple(f.id for f in required), dialect=compiler.dialect)


_OPERATORS = {
    "having": _having,
    "rank": _rank,
    "top_n_within": _top_n_within,
    "share_of_total": _share_of_total,
    "running_total": _running_total,
    "change_vs_previous": _change_vs_previous,
    "compare_snapshots": _compare_snapshots,
    "consecutive_periods": _consecutive_periods,
    "cohort_retention": _cohort_retention,
}
