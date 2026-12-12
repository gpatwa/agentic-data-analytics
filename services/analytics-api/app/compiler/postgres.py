"""Narrow deterministic PostgreSQL compiler for certified analytical intents.

A v1 contract compiles over one physical dataset per query: no joins. A v2
contract may also reach other datasets along approved joins, combine two fact
tables, and compute two-level metrics (`app/compiler/joined.py`). Policy filters
are injected only from typed contract filters and explicit context values.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.compiler.dialects import POSTGRES, IdentifierError, SQLDialect
from packages.platform_contracts.analytics_intent import AnalyticalIntent
from packages.platform_contracts.semantic import (
    SemanticContract,
    SemanticDimension,
    SemanticField,
    SemanticFilter,
    SemanticMetric,
)


class CompilationError(ValueError):
    """Raised when a valid intent needs compiler behavior outside this spike. `code` is a stable word a caller may turn into a plain refusal; the message is never shown to a requester."""

    def __init__(self, message: str = "", code: str = "compile_error") -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class CompiledQuery:
    sql: str
    parameters: dict[str, Any]
    applied_filter_ids: tuple[str, ...] = ()
    dialect: str = "postgres"
    applied_join_ids: tuple[str, ...] = ()  # the certified joins the query used, as evidence; empty for a one-table query


class PostgreSQLCompiler:
    """Compile one validated semantic intent into parameterized PostgreSQL SQL.

    `min_cohort` (default off) is a deployment's minimum group size: every query then carries `HAVING COUNT(*) >= k`, so a
    group or a filtered total built from fewer rows is not returned. Choosing k per dataset sensitivity is a human decision.
    """

    dialect = "postgres"
    sql_dialect: SQLDialect = POSTGRES

    def __init__(self, *, min_cohort: int | None = None) -> None:
        if min_cohort is not None and not 2 <= min_cohort <= 10_000:
            raise ValueError("min_cohort must be between 2 and 10000")
        self.min_cohort = min_cohort

    def compile(
        self,
        intent: AnalyticalIntent,
        contract: SemanticContract,
        policy_values: dict[str, Any] | None = None,
    ) -> CompiledQuery:
        try:
            return self._compile(intent, contract, policy_values)
        except IdentifierError as exc:
            raise CompilationError(f"physical name cannot be used for {self.dialect}: {exc}") from exc

    def _compile(
        self,
        intent: AnalyticalIntent,
        contract: SemanticContract,
        policy_values: dict[str, Any] | None = None,
        *,
        partition_keys: frozenset[str] = frozenset(),
    ) -> CompiledQuery:
        """`partition_keys`: dimension ids the analysis compiler uses only as an operator's hidden entity (`app/compiler/restricted_keys.py`); they may
        then be restricted, since the operator never returns them. Nothing else passes it."""
        intent.validate_against(contract)
        if intent.analysis:
            from app.compiler.analysis import compile_analysis  # builds on this compiler's own output

            return compile_analysis(self, intent, contract, policy_values)
        from app.compiler.joined import (  # here because the join planner is built from this module's helpers
            compile_joined,
            needs_join_plan,
        )

        if needs_join_plan(intent, contract):
            return compile_joined(self, intent, contract, policy_values or {}, partition_keys=partition_keys)
        dataset = _find_by_id(contract.datasets, intent.dataset_id)
        selected_metrics = [_find_by_id(contract.metrics, metric.metric_id) for metric in intent.metrics]
        selected_dimensions = [_find_by_id(contract.dimensions, group.dimension_id) for group in intent.group_by]
        dimensions_by_id = {dimension.id: dimension for dimension in contract.dimensions}
        selected_fields = {field.id: field for field in contract.fields}

        if any(metric.dataset_id != dataset.id for metric in selected_metrics):
            raise CompilationError("this compiler supports metrics from the intent dataset only")
        if any(dimension.dataset_id != dataset.id for dimension in selected_dimensions):
            raise CompilationError("this compiler supports groupings from the intent dataset only")
        metrics_by_id = {metric.id: metric for metric in contract.metrics}
        for metric in selected_metrics:
            if metric.aggregation == "ratio":
                _check_ratio(metric, metrics_by_id, dataset.id)
        grain_keys = {key for metric in selected_metrics for key in metric.grain.key_field_ids}
        _check_access(intent, contract, selected_dimensions, grain_keys, self.min_cohort, partition_keys)
        dimensions = [
            _dimension_sql(group.time_granularity, dimension, selected_fields[dimension.field_id], self.sql_dialect)
            for group, dimension in zip(intent.group_by, selected_dimensions, strict=True)
        ]
        metrics = [_metric_sql(metric, selected_fields, self.sql_dialect, metrics_by_id) for metric in selected_metrics]
        select_items = [
            f"{expression} AS dimension_{index}" for index, expression in enumerate(dimensions)
        ] + [f"{expression} AS metric_{index}" for index, expression in enumerate(metrics)]

        required_filters = _required_filters(intent, contract)
        parameters: dict[str, Any] = {}
        where_parts = _where_clause(
            intent,
            selected_fields,
            dimensions_by_id,
            {dataset.id: "d0"},
            required_filters,
            policy_values or {},
            parameters,
            self.sql_dialect,
        )
        sql_parts = [
            f"SELECT {', '.join(select_items)}",
            f"FROM {self.sql_dialect.quote_dataset(dataset.physical_name)} AS d0",
        ]
        if where_parts:
            sql_parts.append(f"WHERE {' AND '.join(where_parts)}")
        if dimensions:
            sql_parts.append(f"GROUP BY {', '.join(str(index + 1) for index in range(len(dimensions)))}")
        if self.min_cohort:
            sql_parts.append(f"HAVING COUNT(*) >= {int(self.min_cohort)}")
        sql_parts.extend(_order_and_limit(intent))
        return CompiledQuery(
            sql="\n".join(sql_parts),
            parameters=parameters,
            applied_filter_ids=tuple(filter_.id for filter_ in required_filters),
            dialect=self.dialect,
        )


def _check_access(
    intent: AnalyticalIntent, contract: SemanticContract, selected_dimensions: list[SemanticDimension], grain_keys: set[str], min_cohort: int | None,
    partition_keys: frozenset[str] = frozenset(),
) -> None:
    # A restricted field is never offered to a model, but hiding it from a prompt is not enforcement: an intent from any source is checked here. A restricted field may be the
    # measure of a certified aggregate (a distinct count), never a filter or a grouping. The one exception is policy P1 (restricted_keys.py): an
    # analysis operator's hidden entity, in `partition_keys`, which the operator groups by inside its query and never returns.
    restricted = {field.id for field in contract.fields if field.classification == "restricted"}
    if any(filter_.field_id in restricted for filter_ in intent.filters):
        raise CompilationError("a restricted field cannot be used in a filter", code="restricted_field")
    shown = [dimension for dimension in selected_dimensions if dimension.id not in partition_keys]
    if any(dimension.field_id in restricted for dimension in shown):
        raise CompilationError("a restricted field cannot be used as a grouping", code="restricted_field")
    # A query that returns one row per entity is row-level access wearing an aggregate's clothes.
    for group, dimension in zip(intent.group_by, selected_dimensions, strict=True):
        if dimension.dimension_type == "temporal" and not group.time_granularity:
            raise CompilationError("temporal grouping requires a time granularity", code="time_granularity_missing")
    if any(dimension.field_id in grain_keys for dimension in shown):
        raise CompilationError("grouping by a grain key returns one row per entity")
    if min_cohort and any(filter_.field_id in grain_keys for filter_ in intent.filters):
        # With a minimum cohort, a filter on the entity key would isolate single entities or enable exact differencing.
        raise CompilationError("filtering on a grain key is not allowed when a minimum cohort is enforced")


def _order_and_limit(intent: AnalyticalIntent) -> list[str]:
    parts = []
    if intent.sort:
        order_parts = [
            f"{sort.target_kind}_{_sort_index(sort, intent)} {sort.direction.upper()} NULLS LAST"
            for sort in intent.sort
        ]
        parts.append(f"ORDER BY {', '.join(order_parts)}")
    parts.append(f"LIMIT {intent.limit}")
    return parts


def _check_ratio(metric: SemanticMetric, metrics: dict[str, SemanticMetric], dataset_id: str) -> None:
    """A ratio of two plain metrics that share one set of required filters: `SUM(x) / COUNT(DISTINCT y)` over the same rows. Anything else stays refused, because a ratio
    whose two sides need different filters (a refund rate: refunded orders over all orders) needs conditional aggregation, which this compiler does not do, and a filter
    applied to the whole statement would silently change one side."""
    num, den = metrics.get(metric.numerator_metric_id or ""), metrics.get(metric.denominator_metric_id or "")
    if num is None or den is None:
        raise CompilationError("a ratio metric names a numerator and a denominator that are not in the contract", code="ratio_unsupported")
    if num.aggregation == "ratio" or den.aggregation == "ratio":
        raise CompilationError("a ratio of ratios is not supported", code="ratio_unsupported")
    if {"per_entity", "weighted_percentile"} & {num.aggregation, den.aggregation}:
        raise CompilationError("a ratio of a two-level metric or a percentile is not supported", code="ratio_unsupported")
    if num.dataset_id != dataset_id or den.dataset_id != dataset_id:
        raise CompilationError("a ratio metric's numerator and denominator must come from the intent dataset", code="ratio_unsupported")
    if not (set(num.required_filter_ids) == set(den.required_filter_ids) == set(metric.required_filter_ids)):
        raise CompilationError("ratio metrics need the same required filters on the ratio, its numerator and its denominator", code="ratio_unsupported")


def _metric_sql(metric: SemanticMetric, fields: dict[str, SemanticField], d: SQLDialect, metrics: dict[str, SemanticMetric] | None = None) -> str:
    if metric.aggregation == "ratio":
        metrics = metrics or {}
        num, den = metrics[metric.numerator_metric_id or ""], metrics[metric.denominator_metric_id or ""]
        # `* 1.0` keeps the division from truncating integer counts; NULLIF turns a zero denominator into NULL, never an error or an infinity.
        return f"(({_metric_sql(num, fields, d)}) * 1.0 / NULLIF(({_metric_sql(den, fields, d)}), 0))"
    if metric.aggregation == "count":
        return "COUNT(*)"
    field = fields.get(metric.measure_field_id or "")
    if field is None:
        raise CompilationError(f"metric {metric.id} has no supported measure field")
    aggregate = {
        "sum": "SUM",
        "average": "AVG",
        "count_distinct": "COUNT(DISTINCT",
        "min": "MIN",
        "max": "MAX",
    }.get(metric.aggregation)
    if aggregate is None:
        raise CompilationError(f"metric aggregation {metric.aggregation} is not supported")
    column = _column(field, d)
    return f"{aggregate} {column})" if metric.aggregation == "count_distinct" else f"{aggregate}({column})"


def _dimension_sql(
    granularity: str | None, dimension: SemanticDimension, field: SemanticField, d: SQLDialect, alias: str = "d0"
) -> str:
    column = _column(field, d, alias)
    if granularity:
        if dimension.dimension_type != "temporal":
            raise CompilationError("time granularity requires a temporal dimension", code="time_granularity_missing")
        return d.date_trunc(granularity, column)
    return column


def _where_clause(
    intent: AnalyticalIntent,
    fields: dict[str, SemanticField],
    dimensions: dict[str, SemanticDimension],
    aliases: dict[str, str],
    required_filters: list[SemanticFilter],
    policy_values: dict[str, Any],
    parameters: dict[str, Any],
    d: SQLDialect,
) -> list[str]:
    """The WHERE clauses over the datasets in `aliases` (dataset id to table alias); values are added to `parameters`."""
    clauses: list[str] = []
    for filter_ in required_filters:
        field = fields.get(filter_.field_id)
        if field is None or field.dataset_id not in aliases:
            raise CompilationError("required policy filter is outside the intent dataset")
        values = filter_.literal_value if filter_.value_source == "literal" else policy_values.get(filter_.id)
        if values is None:
            raise CompilationError(f"missing policy value for required filter {filter_.id}")
        if not isinstance(values, list):
            values = [values]
        clauses.extend(_filter_parts(_column(field, d, aliases[field.dataset_id]), filter_.operator, values, parameters))
    for filter_ in intent.filters:
        field = fields[filter_.field_id]
        if field.dataset_id not in aliases:
            raise CompilationError("this compiler supports filters from the intent dataset only")
        clauses.extend(_filter_parts(_column(field, d, aliases[field.dataset_id]), filter_.operator, filter_.values, parameters))
    if intent.time_range:
        dimension = dimensions[intent.time_range.dimension_id]
        field = fields[dimension.field_id]
        if field.dataset_id not in aliases:
            raise CompilationError("this compiler supports time ranges from the intent dataset only")
        column = _column(field, d, aliases[field.dataset_id])
        parameter_index = len(parameters)
        if intent.time_range.start:
            key = f"p{parameter_index}"
            clauses.append(f"{column} >= :{key}")
            parameters[key] = intent.time_range.start
            parameter_index += 1
        if intent.time_range.end:
            key = f"p{parameter_index}"
            operator = "<=" if intent.time_range.inclusive_end else "<"
            clauses.append(f"{column} {operator} :{key}")
            parameters[key] = intent.time_range.end
    return clauses


def _filter_parts(column: str, operator_name: str, values: list[Any], parameters: dict[str, Any]) -> list[str]:
    operator = {
        "equals": "=",
        "not_equals": "!=",
        "greater_than": ">",
        "greater_than_or_equal": ">=",
        "less_than": "<",
        "less_than_or_equal": "<=",
    }.get(operator_name)
    if operator:
        key = f"p{len(parameters)}"
        parameters[key] = values[0]
        return [f"{column} {operator} :{key}"]
    keyword = "IN" if operator_name == "in" else "NOT IN"
    placeholders = []
    for value in values:
        key = f"p{len(parameters)}"
        parameters[key] = value
        placeholders.append(f":{key}")
    return [f"{column} {keyword} ({', '.join(placeholders)})"]


def _required_filters(intent: AnalyticalIntent, contract: SemanticContract) -> list[SemanticFilter]:
    selected_ids = {intent.dataset_id}
    selected_ids.update(metric.metric_id for metric in intent.metrics)
    selected_ids.update(group.dimension_id for group in intent.group_by)
    selected_ids.update(filter_.field_id for filter_ in intent.filters)
    selected_metric_ids = {selected.metric_id for selected in intent.metrics}
    required_ids = {
        filter_id
        for metric in contract.metrics
        if metric.id in selected_metric_ids
        for filter_id in metric.required_filter_ids
    }
    required_ids.update(
        filter_id
        for policy in contract.policies
        if set(policy.target_ids) & selected_ids
        for filter_id in policy.required_filter_ids
    )
    filters_by_id = {filter_.id: filter_ for filter_ in contract.filters}
    return [filters_by_id[filter_id] for filter_id in sorted(required_ids)]


def _sort_index(sort: Any, intent: AnalyticalIntent) -> int:
    targets = intent.metrics if sort.target_kind == "metric" else intent.group_by
    target_ids = [item.metric_id if sort.target_kind == "metric" else item.dimension_id for item in targets]
    return target_ids.index(sort.target_id)


def _column(field: SemanticField, d: SQLDialect, alias: str = "d0") -> str:
    return f"{alias}.{d.quote_identifier(field.physical_name)}"


def _find_by_id(values: list[Any], identifier: str) -> Any:
    return next(value for value in values if value.id == identifier)
