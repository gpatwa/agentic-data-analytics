"""Compile intents over a v2 contract that need more than one table, or two levels of aggregation.

The query is built from **blocks**. A block is one aggregation over one fact table: all the plain metrics of one dataset, or one two-level metric.

* **Joins.** A block starts at its metrics' dataset and follows approved many-to-one (or one-to-one) joins to every table it needs for a grouping or a
  filter. Such a join never repeats a fact row, so totals cannot be inflated by it. A path that does not exist, or exists two ways, is refused: the
  compiler never picks one meaning of "by cuisine" over another.
  A join marked `inner` drops unmatched rows only in a query that needs that table. So when such rows exist, a grouped answer adds up to less than the
  ungrouped control total, and the runtime's result check blocks it.
* **History (as of).** A join with `history` also matches on time: the version whose valid_from is at or before the row's event time and whose
  valid_to is after it. It is used only when the join's profile shows no two versions of one key overlap, so it too never repeats a row; a row with
  no version at its time is kept with no value, as any unmatched row is.
* **Two fact tables (drill-across).** Never joined to each other, which would repeat the rows of both. Each is totalled in its own `WITH` block at the
  grouping the question asked for; the blocks are then matched on the grouping values:

      WITH ada_block_0 AS (SELECT <groups>, SUM(..) AS metric_0 FROM payments .. GROUP BY ..),
           ada_block_1 AS (SELECT <groups>, SUM(..) AS metric_1 FROM order_items .. GROUP BY ..),
           ada_groups AS (SELECT dimension_0 FROM ada_block_0 UNION SELECT dimension_0 FROM ada_block_1)
      SELECT g.dimension_0, b0.metric_0, b1.metric_1
      FROM ada_groups AS g
      LEFT JOIN ada_block_0 AS b0 ON b0.dimension_0 IS NOT DISTINCT FROM g.dimension_0
      LEFT JOIN ada_block_1 AS b1 ON b1.dimension_0 IS NOT DISTINCT FROM g.dimension_0

  A group found in only one fact is kept: the other metric is 0 if it is a count and empty (NULL) otherwise. `IS NOT DISTINCT FROM` matches the "no
  value" group to itself. A union of the group values is used rather than a FULL OUTER JOIN, which PostgreSQL cannot do on that condition. Every
  grouping and filter must be reachable from every fact, because applying one to a single side would silently compare different populations.
  With a minimum cohort, a group is returned only when it is large enough in every block.
* **Weighted percentiles** are a block of their own too: the rows with their weights, then the running weight in value order, then the value at the
  wanted position (interpolated between two values as `median` is).
* **Two-level metrics** (`per_entity`): a first block aggregates per entity and grouping, a second aggregates those values. An entity whose rows fall in
  two groups counts in each, with only its rows in that group. A minimum cohort then counts entities, not rows.

Policies: the policy check upstream sees only what the intent names. A table reached only through a join is not named, so if a policy targets it and
nothing the intent names, the query is refused rather than run without that policy having been checked.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.compiler.join_validation import JoinValidationError, validate_join_safety
from app.compiler.postgres import (
    CompilationError,
    CompiledQuery,
    PostgreSQLCompiler,
    _check_access,
    _check_ratio,
    _column,
    _dimension_sql,
    _metric_sql,
    _order_and_limit,
    _required_filters,
    _where_clause,
)
from app.compiler.restricted_keys import people_count
from packages.platform_contracts.analytics_intent import AnalyticalIntent
from packages.platform_contracts.semantic import SemanticContract, SemanticFilter, SemanticJoin, SemanticMetric

_MAX_JOINS_IN_A_PATH = 6


@dataclass(frozen=True)
class _Step:
    """One join as it is walked: from a table already in the query (`parent`) to the one being added (`child`)."""

    join: SemanticJoin
    parent: str
    child: str
    parent_field_ids: tuple[str, ...]
    child_field_ids: tuple[str, ...]


@dataclass(frozen=True)
class _Block:
    root: str  # the fact dataset the block aggregates
    metrics: tuple[tuple[int, SemanticMetric], ...]  # (position in the intent, metric)
    steps: tuple[_Step, ...]  # in the order they are joined
    required_filters: tuple[SemanticFilter, ...]

    @property
    def aliases(self) -> dict[str, str]:
        return {self.root: "d0", **{step.child: f"d{n}" for n, step in enumerate(self.steps, start=1)}}


def needs_join_plan(intent: AnalyticalIntent, contract: SemanticContract) -> bool:
    """True for a v2 contract when the query needs a second table, a two-level metric or a weighted percentile. A v1 contract never does: it compiles exactly as it always has."""
    if contract.contract_version == "v1":
        return False
    metrics = _selected_metrics(intent, contract)
    if any(metric.per_entity or metric.weighted_percentile for metric in metrics):
        return True
    fields = {f.id: f for f in contract.fields}
    named = _named_field_ids(intent, contract) | {f.field_id for f in _required_filters(intent, contract)}
    return bool(({metric.dataset_id for metric in metrics} | {fields[i].dataset_id for i in named}) - {intent.dataset_id})


def compile_joined(
    compiler: PostgreSQLCompiler, intent: AnalyticalIntent, contract: SemanticContract, policy_values: dict[str, Any], *, partition_keys: frozenset[str] = frozenset()
) -> CompiledQuery:
    metrics = _selected_metrics(intent, contract)
    metrics_by_id = {m.id: m for m in contract.metrics}
    dimensions_by_id = {d.id: d for d in contract.dimensions}
    fields = {f.id: f for f in contract.fields}
    selected_dimensions = [dimensions_by_id[g.dimension_id] for g in intent.group_by]
    d = compiler.sql_dialect

    if intent.dataset_id not in {metric.dataset_id for metric in metrics}:
        raise CompilationError("the intent dataset must be the dataset of one of its metrics", code="unsafe_join")
    for metric in metrics:
        if metric.aggregation == "ratio":
            _check_ratio(metric, metrics_by_id, metric.dataset_id)
        if metric.weighted_percentile:
            # A percentile returns one of the stored values (or a point between two), so a restricted value is never its measure or weight.
            if "restricted" in {fields[i].classification for i in (metric.measure_field_id, metric.weighted_percentile.weight_field_id)}:
                raise CompilationError("a restricted field cannot be used in a percentile", code="restricted_field")
        if metric.per_entity:
            # Policy P1 (restricted_keys.py): a restricted entity is grouped by inside the metric and never returned; each group must then hold at
            # least the minimum of people, so the query carries the hidden count, and is refused where that count cannot follow the value.
            if fields[metric.per_entity.entity_field_id].classification == "restricted" and len(metrics) > 1:
                raise CompilationError("a per-person metric over a restricted id is asked on its own", code="restricted_field")
            if metric.per_entity.outer_aggregation == "median" and d.name == "postgres":
                raise CompilationError("a median of per-entity values is not supported on PostgreSQL")
    grain_keys = {key for metric in metrics for key in metric.grain.key_field_ids}
    grain_keys |= {metric.per_entity.entity_field_id for metric in metrics if metric.per_entity}
    _check_access(intent, contract, selected_dimensions, _same_keys(grain_keys, contract), compiler.min_cohort, partition_keys)

    blocks = _blocks(intent, contract, metrics)
    _check_policies_on_joined_data(intent, contract, blocks)

    parameters: dict[str, Any] = {}
    with_items: list[tuple[str, list[str]]] = []
    selects: list[list[str]] = []
    group_count = len(intent.group_by)
    names = [f"dimension_{i}" for i in range(group_count)]
    for number, block in enumerate(blocks):
        aliases = block.aliases
        dimensions = [
            _dimension_sql(group.time_granularity, dimension, fields[dimension.field_id], d, aliases[fields[dimension.field_id].dataset_id])
            for group, dimension in zip(intent.group_by, selected_dimensions, strict=True)
        ]
        where = _where_clause(intent, fields, dimensions_by_id, aliases, list(block.required_filters), policy_values, parameters, d)
        source = _from_clause(block, contract, d)
        grouped = [f"{expression} AS {name}" for expression, name in zip(dimensions, names, strict=True)]
        ordinals = [str(i + 1) for i in range(group_count)]
        per_entity = block.metrics[0][1].per_entity
        if per_entity:
            index, metric = block.metrics[0]
            entity = _column(fields[per_entity.entity_field_id], d)
            hidden = fields[per_entity.entity_field_id].classification == "restricted"
            inner = metric.model_copy(update={"aggregation": per_entity.inner_aggregation, "per_entity": None})
            entity_name = f"ada_entity_{number}"
            values = [*grouped, f"{_metric_sql(inner, fields, d)} AS ada_value", *([f"{entity} AS ada_entity"] if hidden else [])]
            parts = [f"SELECT {', '.join(values)}", *source]
            parts.append(f"WHERE {' AND '.join([*where, f'{entity} IS NOT NULL'])}")
            parts.append(f"GROUP BY {', '.join([*ordinals, entity])}")
            with_items.append((entity_name, parts))
            outer = {"average": "AVG", "sum": "SUM", "min": "MIN", "max": "MAX", "median": "MEDIAN"}[per_entity.outer_aggregation]
            people = [people_count("ada_entity")] if hidden else []
            select = [f"SELECT {', '.join([*names, f'{outer}(ada_value) AS metric_{index}', *people])}", f"FROM {entity_name}"]
        elif block.metrics[0][1].weighted_percentile:
            index, metric = block.metrics[0]
            select = _percentile_block(number, index, metric, fields, grouped, names, source, where, d, with_items)
        else:
            values = [f"{_metric_sql(metric, fields, d, metrics_by_id)} AS metric_{index}" for index, metric in block.metrics]
            select = [f"SELECT {', '.join([*grouped, *values])}", *source]
            if where:
                select.append(f"WHERE {' AND '.join(where)}")
        if group_count:
            select.append(f"GROUP BY {', '.join(ordinals)}")
        if compiler.min_cohort:
            select.append(f"HAVING COUNT(*) >= {int(compiler.min_cohort)}")
        selects.append(select)

    if len(blocks) == 1:
        final = selects[0]
    else:
        block_names = [f"ada_block_{n}" for n in range(len(blocks))]
        with_items.extend(zip(block_names, selects, strict=True))
        final = _combine(blocks, block_names, names, with_items, compiler.min_cohort)
    sql_parts: list[str] = []
    if with_items:
        sql_parts.append("WITH " + ",\n".join(f"{name} AS (\n" + "\n".join(parts) + "\n)" for name, parts in with_items))
    sql_parts.extend(final)
    sql_parts.extend(_order_and_limit(intent))
    return CompiledQuery(
        sql="\n".join(sql_parts),
        parameters=parameters,
        applied_filter_ids=tuple(sorted({f.id for block in blocks for f in block.required_filters})),
        dialect=compiler.dialect,
        applied_join_ids=tuple(sorted({step.join.id for block in blocks for step in block.steps})),
    )


def _percentile_block(
    number: int, index: int, metric: SemanticMetric, fields: dict[str, Any], grouped: list[str], names: list[str], source: list[str], where: list[str], d: Any,
    with_items: list[tuple[str, list[str]]],
) -> list[str]:
    """Adds the two blocks of a weighted percentile to `with_items` and returns the SELECT over the second (without its GROUP BY).

    Written out `weight` times each and sorted, the rows sit at positions 0 to total-1. The percentile is at position p * (total - 1); the row at
    position k is the first whose running weight passes k. Between two positions the two values are interpolated.
    """
    spec = metric.weighted_percentile
    value, weight = _column(fields[metric.measure_field_id], d), _column(fields[spec.weight_field_id], d)
    rows_name, running_name = f"ada_weighted_{number}", f"ada_running_{number}"
    rows = [f"SELECT {', '.join([*grouped, f'{value} AS ada_value', f'{weight} AS ada_weight'])}", *source]
    rows.append(f"WHERE {' AND '.join([*where, f'{value} IS NOT NULL', f'{weight} > 0'])}")
    partition = f"PARTITION BY {', '.join(names)}" if names else ""
    running = [
        f"SELECT {', '.join([*names, 'ada_value'])}, "
        f"SUM(ada_weight) OVER ({partition} ORDER BY ada_value ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS ada_running, "
        f"SUM(ada_weight) OVER ({partition}) AS ada_total",
        f"FROM {rows_name}",
    ]
    with_items.extend([(rows_name, rows), (running_name, running)])
    position = f"({float(spec.p)!r} * (ada_total - 1))"
    low = f"MIN(CASE WHEN ada_running > FLOOR({position}) THEN ada_value END)"
    high = f"MIN(CASE WHEN ada_running > CEIL({position}) THEN ada_value END)"
    result = f"{low} + MAX({position} - FLOOR({position})) * ({high} - {low})"
    return [f"SELECT {', '.join([*names, f'{result} AS metric_{index}'])}", f"FROM {running_name}"]


def _combine(
    blocks: list[_Block], block_names: list[str], names: list[str], with_items: list[tuple[str, list[str]]], min_cohort: int | None
) -> list[str]:
    """Match the blocks on their grouping values. Adds the list of group values to `with_items` and returns the final SELECT."""
    columns = []
    for number, block in enumerate(blocks):
        for index, metric in block.metrics:
            value = f"b{number}.metric_{index}"
            # A group this fact has no rows for: its count is 0, not unknown. With a minimum cohort the group is dropped instead.
            if metric.aggregation in ("count", "count_distinct") and names and not min_cohort:
                value = f"COALESCE({value}, 0)"
            columns.append((index, f"{value} AS metric_{index}"))
    values = [column for _, column in sorted(columns)]
    if not names:  # each block is exactly one row
        return [f"SELECT {', '.join(values)}", f"FROM {block_names[0]} AS b0", *(f"CROSS JOIN {name} AS b{n}" for n, name in enumerate(block_names[1:], start=1))]
    union = "\nUNION\n".join(f"SELECT {', '.join(names)} FROM {name}" for name in block_names)
    with_items.append(("ada_groups", [union]))
    kind = "INNER" if min_cohort else "LEFT"
    parts = [f"SELECT {', '.join([*(f'g.{name} AS {name}' for name in names), *values])}", "FROM ada_groups AS g"]
    for number, name in enumerate(block_names):
        match = " AND ".join(f"b{number}.{column} IS NOT DISTINCT FROM g.{column}" for column in names)
        parts.append(f"{kind} JOIN {name} AS b{number} ON {match}")
    return parts


def _selected_metrics(intent: AnalyticalIntent, contract: SemanticContract) -> list[SemanticMetric]:
    by_id = {m.id: m for m in contract.metrics}
    return [by_id[m.metric_id] for m in intent.metrics]


def _named_field_ids(intent: AnalyticalIntent, contract: SemanticContract) -> set[str]:
    """The fields the intent itself reads for groupings, filters and its time range."""
    dimensions = {d.id: d.field_id for d in contract.dimensions}
    named = {dimensions[g.dimension_id] for g in intent.group_by} | {f.field_id for f in intent.filters}
    if intent.time_range:
        named.add(dimensions[intent.time_range.dimension_id])
    return named


def _blocks(intent: AnalyticalIntent, contract: SemanticContract, metrics: list[SemanticMetric]) -> list[_Block]:
    grouped: dict[str, list[tuple[int, SemanticMetric]]] = {}
    for index, metric in enumerate(metrics):
        own_block = metric.per_entity or metric.weighted_percentile
        key = f"own:{index}" if own_block else f"plain:{metric.dataset_id}"
        grouped.setdefault(key, []).append((index, metric))
    fields = {f.id: f for f in contract.fields}
    named = {fields[i].dataset_id for i in _named_field_ids(intent, contract)}
    blocks = []
    for members in grouped.values():
        root = members[0][1].dataset_id
        own = intent.model_copy(update={"dataset_id": root, "metrics": [intent.metrics[i] for i, _ in members], "sort": []})
        try:
            validate_join_safety(own, contract)
        except JoinValidationError as exc:
            raise CompilationError(str(exc), code="unsafe_join") from exc
        steps = _join_tree(root, named, contract)
        # A policy's required filter may sit on a table the question did not need, and joining that table may bring in a further policy.
        while True:
            required = _block_filters(intent, contract, root, members, steps)
            wider = _join_tree(root, named | {fields[f.field_id].dataset_id for f in required}, contract)
            if {s.child for s in wider} == {s.child for s in steps}:
                break
            steps = wider
        blocks.append(_Block(root, tuple(members), tuple(wider), tuple(required)))
    return blocks


def _block_filters(
    intent: AnalyticalIntent, contract: SemanticContract, root: str, members: list[tuple[int, SemanticMetric]], steps: list[_Step]
) -> list[SemanticFilter]:
    """The filters this block must carry: its own metrics' certified filters, and those of every policy on anything it reads. Another fact's
    metric filters are not applied to it, since they say what that other metric means."""
    used = {root, *(s.child for s in steps), *(metric.id for _, metric in members)}
    used |= {g.dimension_id for g in intent.group_by} | {f.field_id for f in intent.filters}
    if intent.time_range:
        used.add(intent.time_range.dimension_id)
    wanted = {i for _, metric in members for i in metric.required_filter_ids}
    wanted |= {i for policy in contract.policies if used.intersection(policy.target_ids) for i in policy.required_filter_ids}
    by_id = {f.id: f for f in contract.filters}
    return [by_id[i] for i in sorted(wanted)]


def _join_tree(root: str, targets: set[str], contract: SemanticContract) -> list[_Step]:
    """The joins that connect `root` to every target, each table once and parents before children."""
    chosen: dict[str, _Step] = {}
    order: list[_Step] = []
    paths = sorted(((target, _only_path(root, target, contract)) for target in targets - {root}), key=lambda item: (len(item[1]), item[0]))
    for _, path in paths:
        for step in path:
            if step.child not in chosen:
                chosen[step.child] = step
                order.append(step)
            elif chosen[step.child] != step:
                raise CompilationError(f"more than one join path leads to {step.child}", code="ambiguous_join")
    return order


def _only_path(root: str, target: str, contract: SemanticContract) -> list[_Step]:
    edges: dict[str, list[_Step]] = {}
    for join in contract.joins:
        if not join.approved or join.cardinality not in ("many_to_one", "one_to_one"):
            continue
        forward = _Step(join, join.from_dataset_id, join.to_dataset_id, tuple(join.from_field_ids), tuple(join.to_field_ids))
        edges.setdefault(forward.parent, []).append(forward)
        if join.cardinality == "one_to_one":
            edges.setdefault(join.to_dataset_id, []).append(_Step(join, join.to_dataset_id, join.from_dataset_id, forward.child_field_ids, forward.parent_field_ids))
    found: list[list[_Step]] = []

    def walk(at: str, path: list[_Step], seen: set[str]) -> None:
        if len(found) > 1 or len(path) >= _MAX_JOINS_IN_A_PATH:
            return
        for step in edges.get(at, []):
            if step.child == target:
                found.append([*path, step])
            elif step.child not in seen:
                walk(step.child, [*path, step], seen | {step.child})

    walk(root, [], {root})
    if not found:
        raise CompilationError(f"no approved many-to-one join path from {root} to {target}", code="unsafe_join")
    if len(found) > 1:
        raise CompilationError(f"more than one join path from {root} to {target}", code="ambiguous_join")
    for step in found[0]:
        if step.join.history is not None:
            if step.join.cardinality != "many_to_one":
                raise CompilationError(f"join {step.join.id} reads history, which is only supported many-to-one", code="unsafe_join")
            if step.join.evidence is None:
                raise CompilationError(f"join {step.join.id} reads history and has no profile showing its versions do not overlap", code="unsafe_join")
        if step.join.evidence is not None and step.join.evidence_problems(step.join.evidence):
            raise CompilationError(f"the profiled data does not support the cardinality of join {step.join.id}", code="unsafe_join")
    return found[0]


def _from_clause(block: _Block, contract: SemanticContract, d: Any) -> list[str]:
    datasets = {item.id: item for item in contract.datasets}
    fields = {f.id: f for f in contract.fields}
    aliases = block.aliases
    parts = [f"FROM {d.quote_dataset(datasets[block.root].physical_name)} AS d0"]
    for step in block.steps:
        conditions = [
            f"{_column(fields[left], d, aliases[step.parent])} = {_column(fields[right], d, aliases[step.child])}"
            for left, right in zip(step.parent_field_ids, step.child_field_ids, strict=True)
        ]
        history = step.join.history
        if history:  # a history join is only walked forward, so the event is on the parent and the validity on the child
            event = _column(fields[history.event_field_id], d, aliases[step.parent])
            conditions.append(f"{_column(fields[history.valid_from_field_id], d, aliases[step.child])} <= {event}")
            conditions.append(f"{event} < {_column(fields[history.valid_to_field_id], d, aliases[step.child])}")
        on = " AND ".join(conditions)
        keyword = "INNER JOIN" if step.join.join_type == "inner" else "LEFT JOIN"
        parts.append(f"{keyword} {d.quote_dataset(datasets[step.child].physical_name)} AS {aliases[step.child]} ON {on}")
    return parts


def _same_keys(keys: set[str], contract: SemanticContract) -> set[str]:
    """`keys` plus every field an approved join says holds the same value: grouping by `orders.id` is grouping by `items.order_id`."""
    out = set(keys)
    pairs = [pair for join in contract.joins if join.approved for pair in zip(join.from_field_ids, join.to_field_ids, strict=True)]
    while True:
        more = {b for a, b in pairs if a in out} | {a for a, b in pairs if b in out}
        if more <= out:
            return out
        out |= more


def _check_policies_on_joined_data(intent: AnalyticalIntent, contract: SemanticContract, blocks: list[_Block]) -> None:
    named = {intent.dataset_id, *(m.metric_id for m in intent.metrics), *(g.dimension_id for g in intent.group_by), *(f.field_id for f in intent.filters)}
    if intent.time_range:
        named.add(intent.time_range.dimension_id)
    reached = {dataset_id for block in blocks for dataset_id in block.aliases} - {intent.dataset_id}
    hidden = set(reached)
    hidden |= {f.id for f in contract.fields if f.dataset_id in reached}
    hidden |= {e.id for e in contract.entities if e.dataset_id in reached}
    hidden |= {d.id for d in contract.dimensions if d.dataset_id in reached}
    for policy in contract.policies:
        targets = set(policy.target_ids)
        if targets & hidden and not targets & named:
            raise CompilationError(f"policy {policy.id} covers joined data that the policy check did not see", code="policy_on_joined_data")
