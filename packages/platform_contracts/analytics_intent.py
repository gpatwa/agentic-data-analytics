"""Typed, dialect-neutral analytical intent for certified semantic contracts."""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_serializer, model_validator

from packages.platform_contracts.semantic import SemanticContract

ANALYTICAL_INTENT_VERSION = "v1"
Scalar = bool | int | float | str


class IntentModel(BaseModel):
    """Reject undeclared fields, including raw SQL, from planner output."""

    model_config = ConfigDict(extra="forbid")


class SemanticContractReference(IntentModel):
    contract_id: str = Field(min_length=1, max_length=255)
    contract_version: str = Field(min_length=1, max_length=255)


class IntentMetric(IntentModel):
    metric_id: str = Field(min_length=1, max_length=255)
    alias: str | None = Field(default=None, min_length=1, max_length=255)


class IntentGrouping(IntentModel):
    dimension_id: str = Field(min_length=1, max_length=255)
    time_granularity: Literal["day", "week", "month", "quarter", "year"] | None = None


class IntentTimeRange(IntentModel):
    dimension_id: str = Field(min_length=1, max_length=255)
    start: datetime | None = None
    end: datetime | None = None
    inclusive_end: bool = True

    @model_validator(mode="after")
    def validate_bounds(self) -> "IntentTimeRange":
        if self.start and self.end and self.start > self.end:
            raise ValueError("time range start must be before or equal to end")
        return self


class IntentFilter(IntentModel):
    field_id: str = Field(min_length=1, max_length=255)
    operator: Literal[
        "equals",
        "not_equals",
        "in",
        "not_in",
        "greater_than",
        "greater_than_or_equal",
        "less_than",
        "less_than_or_equal",
    ]
    values: list[Scalar] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def validate_operator_values(self) -> "IntentFilter":
        if self.operator in {"in", "not_in"} and len(self.values) < 1:
            raise ValueError(f"{self.operator} filters require one or more values")
        if self.operator not in {"in", "not_in"} and len(self.values) != 1:
            raise ValueError(f"{self.operator} filters require exactly one value")
        return self


class IntentSort(IntentModel):
    target_kind: Literal["metric", "dimension"]
    target_id: str = Field(min_length=1, max_length=255)
    direction: Literal["asc", "desc"] = "asc"


# operator -> (parameters it needs, parameters it may also take). Any other parameter is refused, so a misread request fails loudly.
ANALYSIS_PARAMETERS: dict[str, tuple[frozenset[str], frozenset[str]]] = {
    "having": (frozenset({"metric_id", "comparison", "value"}), frozenset()),
    "top_n_within": (frozenset({"metric_id", "partition_dimension_id", "n"}), frozenset({"direction"})),
    "share_of_total": (frozenset({"metric_id"}), frozenset({"partition_dimension_id"})),
    "running_total": (frozenset({"metric_id", "order_dimension_id"}), frozenset()),
    "rank": (frozenset({"metric_id"}), frozenset({"partition_dimension_id", "direction"})),
    "change_vs_previous": (frozenset({"metric_id", "order_dimension_id"}), frozenset()),
    "compare_snapshots": (frozenset({"metric_id", "order_dimension_id", "first_period", "second_period"}), frozenset()),
    "consecutive_periods": (frozenset({"entity_dimension_id", "order_dimension_id", "min_run"}), frozenset()),
    "state_transition": (frozenset({"transition_id"}), frozenset()),
    "cohort_retention": (frozenset({"entity_dimension_id", "order_dimension_id"}), frozenset()),
}
_PERIODIC = ("change_vs_previous", "compare_snapshots", "consecutive_periods", "cohort_retention")  # the order dimension is a time grouping with a grain


class IntentAnalysis(IntentModel):
    """One calculation over the grouped result: the metrics are totalled by `group_by` first, then this is applied to those totals.

    - `having`: keep the groups whose `metric_id` compares as `comparison` `value`.
    - `top_n_within`: the `n` highest (`direction` asc: lowest) groups by the metric inside each value of the partition dimension. Ties at the cut are all kept.
    - `share_of_total`: each group's part of the total of its partition, or of everything when no partition is named. Sums and counts only.
    - `running_total`: the metric added up along the order dimension, separately for each combination of the other groupings. Sums and counts only.
    - `rank`: each group's position by the metric (1 is highest unless `direction` is asc), inside the partition if one is named. Ties share a rank.
    - `change_vs_previous`: each period's metric beside the previous one, the difference and the percent change. What "previous" means and what a
      previous value of zero gives are the metric's certified `change_rule`.
    - `compare_snapshots`: the metric in the period holding `first_period` against the one holding `second_period`, for each combination of the other
      groupings, with the groups only one of them has.
    - `consecutive_periods`: the runs of at least `min_run` periods in a row in which an entity has any row. Several rows in one period count once.
    - `cohort_retention`: each entity's cohort is the first period in which it has any row; for each cohort and each later period (as an offset of
      whole periods from the cohort, 0 being the cohort's own), the share of the cohort with any row in that period. Months, quarters or years.
    - `state_transition`: how many entities moved from each state to each state under the contract's certified mapping `transition_id`. The intent's one
      metric is the distinct count of the entities with events; its filters and time range say which events count.
    """

    operator: Literal[
        "having", "top_n_within", "share_of_total", "running_total", "rank", "change_vs_previous", "compare_snapshots", "consecutive_periods", "state_transition",
        "cohort_retention",
    ]
    metric_id: str | None = Field(default=None, min_length=1, max_length=255)
    comparison: Literal["equals", "not_equals", "greater_than", "greater_than_or_equal", "less_than", "less_than_or_equal"] | None = None
    value: int | float | None = Field(default=None, allow_inf_nan=False)
    partition_dimension_id: str | None = Field(default=None, min_length=1, max_length=255)
    order_dimension_id: str | None = Field(default=None, min_length=1, max_length=255)
    n: int | None = Field(default=None, ge=1, le=100)
    direction: Literal["asc", "desc"] | None = None
    first_period: datetime | None = None
    second_period: datetime | None = None
    entity_dimension_id: str | None = Field(default=None, min_length=1, max_length=255)
    min_run: int | None = Field(default=None, ge=2, le=1_000)
    transition_id: str | None = Field(default=None, min_length=1, max_length=255)

    @model_serializer(mode="wrap")
    def _omit_unused(self, handler):
        return {key: value for key, value in handler(self).items() if value is not None}

    @model_validator(mode="after")
    def validate_parameters(self) -> "IntentAnalysis":
        needed, optional = ANALYSIS_PARAMETERS[self.operator]
        given = {name for name in type(self).model_fields if name != "operator" and getattr(self, name) is not None}
        if needed - given:
            raise ValueError(f"{self.operator} needs: {', '.join(sorted(needed - given))}")
        if given - needed - optional:
            raise ValueError(f"{self.operator} does not take: {', '.join(sorted(given - needed - optional))}")
        return self


class AnalyticalIntent(IntentModel):
    """A semantic request that is independent of database and SQL dialect."""

    intent_version: Literal[ANALYTICAL_INTENT_VERSION] = ANALYTICAL_INTENT_VERSION
    query_id: str = Field(min_length=1, max_length=255)
    tenant_id: str = Field(min_length=1, max_length=255)
    dataset_id: str = Field(min_length=1, max_length=255)
    semantic_contract: SemanticContractReference
    metrics: list[IntentMetric] = Field(min_length=1, max_length=10)
    group_by: list[IntentGrouping] = Field(default_factory=list, max_length=10)
    time_range: IntentTimeRange | None = None
    filters: list[IntentFilter] = Field(default_factory=list, max_length=20)
    sort: list[IntentSort] = Field(default_factory=list, max_length=5)
    limit: int = Field(default=100, ge=1, le=1_000)
    analysis: IntentAnalysis | None = None

    @model_serializer(mode="wrap")
    def _omit_absent_analysis(self, handler):
        data = handler(self)
        if data.get("analysis") is None:  # left out, so an intent without one serialises (and fingerprints) exactly as before
            data.pop("analysis", None)
        return data

    @model_validator(mode="after")
    def validate_shape(self) -> "AnalyticalIntent":
        metric_ids = [metric.metric_id for metric in self.metrics]
        if len(metric_ids) != len(set(metric_ids)):
            raise ValueError("intent metric IDs must be unique")
        dimension_ids = [grouping.dimension_id for grouping in self.group_by]
        if len(dimension_ids) != len(set(dimension_ids)):
            raise ValueError("intent grouping dimension IDs must be unique")
        for sort in self.sort:
            selected_ids = metric_ids if sort.target_kind == "metric" else dimension_ids
            if sort.target_id not in selected_ids:
                raise ValueError(f"sort target {sort.target_id} is not selected by the intent")
        if self.analysis:
            _check_analysis(self.analysis, metric_ids, self.group_by)
        return self

    def validate_against(self, contract: SemanticContract) -> "AnalyticalIntent":
        """Confirm all IDs and scope belong to one exact semantic contract."""
        if contract.id != self.semantic_contract.contract_id:
            raise ValueError("intent semantic contract ID does not match the supplied contract")
        if contract.version != self.semantic_contract.contract_version:
            raise ValueError("intent semantic contract version does not match the supplied contract")
        if contract.tenant_id != self.tenant_id:
            raise ValueError("intent tenant does not match the supplied contract")
        if self.dataset_id not in {dataset.id for dataset in contract.datasets}:
            raise ValueError("intent dataset is not defined by the supplied contract")

        _require_selected_ids("intent metric", [metric.metric_id for metric in self.metrics], contract.metrics)
        _require_selected_ids("intent grouping", [group.dimension_id for group in self.group_by], contract.dimensions)
        _require_selected_ids("intent filter", [filter_.field_id for filter_ in self.filters], contract.fields)
        if self.time_range:
            _require_selected_ids("intent time range", [self.time_range.dimension_id], contract.dimensions)
            time_dimension = next(
                dimension
                for dimension in contract.dimensions
                if dimension.id == self.time_range.dimension_id
            )
            if time_dimension.dimension_type != "temporal":
                raise ValueError("intent time range must reference a temporal dimension")
        if self.analysis and self.analysis.operator in _PERIODIC:
            ordered = next(d for d in contract.dimensions if d.id == self.analysis.order_dimension_id)
            if ordered.dimension_type != "temporal":
                raise ValueError(f"{self.analysis.operator} compares periods, so it is ordered by a temporal dimension")
        if self.analysis and self.analysis.transition_id:
            if self.analysis.transition_id not in {t.id for t in contract.state_transitions}:
                raise ValueError(f"unknown state transition ID: {self.analysis.transition_id}")
        if self.analysis and self.analysis.operator == "running_total":
            ordered = next(d for d in contract.dimensions if d.id == self.analysis.order_dimension_id)
            if ordered.dimension_type not in ("temporal", "numeric"):
                raise ValueError("a running total is ordered by a temporal or numeric dimension")
        return self


def _check_analysis(analysis: IntentAnalysis, metric_ids: list[str], group_by: list[IntentGrouping]) -> None:
    """The operator's references must be things the intent itself selects, so the policy checks over the intent have already seen them."""
    dimension_ids = [grouping.dimension_id for grouping in group_by]
    if analysis.operator == "state_transition":
        if dimension_ids or len(metric_ids) != 1:
            raise ValueError("state_transition takes one metric and no groupings: it returns the states")
        return
    if analysis.metric_id and analysis.metric_id not in metric_ids:
        raise ValueError(f"analysis metric {analysis.metric_id} is not selected by the intent")
    for named in (analysis.partition_dimension_id, analysis.order_dimension_id, analysis.entity_dimension_id):
        if named and named not in dimension_ids:
            raise ValueError(f"analysis dimension {named} is not one of the intent's groupings")
    if not dimension_ids:
        raise ValueError(f"{analysis.operator} needs at least one grouping")
    if analysis.partition_dimension_id and len(dimension_ids) < 2:
        raise ValueError(f"{analysis.operator} within a partition needs a second grouping to compare inside it")
    if analysis.operator in _PERIODIC:
        if not next(g for g in group_by if g.dimension_id == analysis.order_dimension_id).time_granularity:
            raise ValueError(f"{analysis.operator} needs a time granularity on {analysis.order_dimension_id}")
    if analysis.operator == "compare_snapshots":
        if len(metric_ids) != 1:
            raise ValueError("compare_snapshots compares one metric")
        if analysis.first_period == analysis.second_period:
            raise ValueError("compare_snapshots needs two different periods")
    if analysis.operator in ("consecutive_periods", "cohort_retention") and analysis.entity_dimension_id == analysis.order_dimension_id:
        raise ValueError(f"{analysis.operator} needs an entity apart from the time it is followed over")
    if analysis.operator == "cohort_retention":
        grain = next(g for g in group_by if g.dimension_id == analysis.order_dimension_id).time_granularity
        if grain not in ("month", "quarter", "year"):
            raise ValueError("cohort_retention counts whole months, quarters or years")


def _require_selected_ids(kind: str, selected_ids: list[str], available: list[BaseModel]) -> None:
    available_ids = {item.id for item in available}
    missing = sorted(identifier for identifier in selected_ids if identifier not in available_ids)
    if missing:
        raise ValueError(f"unknown {kind} ID(s): {', '.join(missing)}")
