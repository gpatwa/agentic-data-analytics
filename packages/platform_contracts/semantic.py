"""Versioned, catalog-neutral semantic contracts for governed analytics.

These models describe certified analytical meaning without embedding warehouse
SQL. A later registry resolves versions, an intent planner selects IDs, and a
compiler turns only validated contracts into dialect-specific SQL.

Format versions: `v1` is the original format and is read exactly as before. `v2` adds modelling for more than one table: a dataset's `kind`, a join's
`join_type`, `role`, `history` and profiled `evidence`, two-level (`per_entity`) and `weighted_percentile` metrics, a metric's `change_rule` and the
contract's `state_transitions`. Those fields are refused in a `v1` document, so that
a reader that only knows `v1` rejects a contract that uses them instead of silently ignoring them and computing a different number.
"""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_serializer, model_validator

from packages.platform_contracts.semantic_terms import (
    MAX_SYNONYMS,
    contains_phrase,
    normalize_term,
    normalize_value,
    synonym_problem,
)

SEMANTIC_CONTRACT_VERSION = "v2"
MAX_KNOWN_VALUES = 50


def _check_synonyms(values: list[str]) -> list[str]:
    if len(values) > MAX_SYNONYMS:
        raise ValueError("synonym_count")
    problem = next((p for p in map(synonym_problem, values) if p), None)
    if problem:
        raise ValueError(problem)
    keys = [normalize_term(v) for v in values]
    if len(keys) != len(set(keys)):
        raise ValueError("synonym_duplicate")
    return values


class _Worded(BaseModel):
    """Optional certified business words. Empty by default, and left out of a dump when empty, so a contract without them hashes as before."""

    synonyms: list[str] = Field(default_factory=list)

    @field_validator("synonyms")
    @classmethod
    def _synonyms(cls, value: list[str]) -> list[str]:
        return _check_synonyms(value)

    @model_serializer(mode="wrap")
    def _omit_empty_words(self, handler):
        data = handler(self)
        if not data.get("synonyms", True):
            data.pop("synonyms", None)
        if "known_values" in data and not data["known_values"]:
            data.pop("known_values")
        if "display_name" in data and data["display_name"] is None:
            data.pop("display_name")
        if "unit" in data and data["unit"] is None:
            data.pop("unit")
        for key in ("kind", "per_entity", "weighted_percentile", "change_rule"):
            if key in data and data[key] is None:
                data.pop(key)
        return data


class SemanticOwner(BaseModel):
    id: str = Field(min_length=1, max_length=255)
    display_name: str = Field(min_length=1, max_length=255)
    owner_type: Literal["team", "person", "service"]
    contact_reference: str | None = Field(default=None, max_length=512)


class SemanticDataset(_Worded):
    id: str = Field(min_length=1, max_length=255)
    display_name: str = Field(min_length=1, max_length=255)
    source_asset_id: str = Field(min_length=1, max_length=512)
    physical_name: str = Field(min_length=1, max_length=255)
    description: str = Field(min_length=1, max_length=2_000)
    owner_ids: list[str] = Field(min_length=1)
    # v2: what the table is in a model of several. Optional, and nothing is inferred from it.
    kind: Literal["fact", "dimension", "bridge", "mart"] | None = None


class SemanticField(_Worded):
    id: str = Field(min_length=1, max_length=255)
    dataset_id: str = Field(min_length=1, max_length=255)
    physical_name: str = Field(min_length=1, max_length=255)
    data_type: Literal["string", "integer", "decimal", "boolean", "date", "timestamp"]
    classification: Literal["public", "internal", "confidential", "restricted"] = "internal"
    # The values this field holds, profiled when the contract was certified (low-cardinality text only). With them the model is shown the exact stored spelling, a requested value is
    # matched after case and whitespace are normalised, and a value that is not in the list is refused as "not found" instead of answering 0. Empty means no list: nothing changes.
    known_values: list[str] = Field(default_factory=list, max_length=MAX_KNOWN_VALUES)

    @field_validator("known_values")
    @classmethod
    def _known_values(cls, value: list[str]) -> list[str]:
        seen: set[str] = set()
        for item in value:
            if not item.strip() or len(item) > 120 or any(ord(ch) < 32 for ch in item):
                raise ValueError("known_value_shape")
            key = normalize_value(item)
            if key in seen:
                raise ValueError("known_values_collide")  # two stored spellings of one value: the data needs cleaning before this field can carry a list
            seen.add(key)
        return value

    @model_validator(mode="after")
    def _restricted_has_no_list(self) -> "SemanticField":
        if self.known_values and self.classification == "restricted":
            raise ValueError("restricted_field_has_values")
        if self.known_values and self.data_type != "string":
            raise ValueError("known_values_are_text_only")
        return self


class SemanticGrain(BaseModel):
    kind: Literal["row", "entity", "transaction", "order", "item", "custom"]
    key_field_ids: list[str] = Field(min_length=1)


class SemanticEntity(BaseModel):
    id: str = Field(min_length=1, max_length=255)
    dataset_id: str = Field(min_length=1, max_length=255)
    grain: SemanticGrain
    owner_ids: list[str] = Field(min_length=1)


class SemanticDimension(_Worded):
    id: str = Field(min_length=1, max_length=255)
    display_name: str | None = Field(default=None, min_length=1, max_length=255)
    dataset_id: str = Field(min_length=1, max_length=255)
    field_id: str = Field(min_length=1, max_length=255)
    entity_id: str | None = Field(default=None, max_length=255)
    dimension_type: Literal["categorical", "numeric", "temporal", "identifier"]
    owner_ids: list[str] = Field(min_length=1)


class SemanticUnit(BaseModel):
    """What a metric's number is measured in. Optional; absent means the contract does not say, and answers show a bare number.

    A currency names an ISO 4217 code; a count names what is counted. Only a certified contract's unit is shown as certified."""

    kind: Literal["currency", "count"]
    code: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    label: str | None = Field(default=None, min_length=1, max_length=64)

    @model_serializer(mode="wrap")
    def _omit_empty(self, handler):
        return {k: v for k, v in handler(self).items() if v is not None}

    @model_validator(mode="after")
    def _shape(self) -> "SemanticUnit":
        if self.kind == "currency" and not self.code:
            raise ValueError("currency_unit_needs_code")
        if self.kind == "count" and (self.code or not self.label):
            raise ValueError("count_unit_needs_label_only")
        return self


class SemanticPerEntity(BaseModel):
    """v2: a metric in two levels, such as average items per order. First `inner_aggregation` of the metric's measure for each value of the entity field,
    then `outer_aggregation` over those per-entity values. Rows with no entity value belong to no entity and are left out."""

    entity_field_id: str = Field(min_length=1, max_length=255)
    inner_aggregation: Literal["sum", "average", "count", "count_distinct", "min", "max"]
    outer_aggregation: Literal["average", "sum", "min", "max", "median"]


class SemanticWeightedPercentile(BaseModel):
    """v2: the `p`th percentile of the metric's measure, where each row counts `weight_field_id` times (a table of "searches, number of users").

    It equals the percentile of the rows written out that many times, interpolating between the two middle values as `median` does. Rows with no
    value, or a weight that is missing, zero or negative, are left out."""

    weight_field_id: str = Field(min_length=1, max_length=255)
    p: float = Field(ge=0, le=1)


class SemanticChangeRule(BaseModel):
    """v2: how this metric's change against the previous period is read. Part of what the metric means, so it is certified with it and has no default.

    `previous`: `recorded_period` compares with the last period that has rows, however long ago; `calendar_period` compares with the period just
    before on the calendar, and says nothing if that one has no rows.
    `on_zero`: when the previous value is zero there is no percent change. `null` leaves it empty; `not_applicable` also says "n/a" beside it, so it
    can be told apart from a period with nothing to compare with."""

    previous: Literal["recorded_period", "calendar_period"]
    on_zero: Literal["null", "not_applicable"]


class SemanticMetric(_Worded):
    id: str = Field(min_length=1, max_length=255)
    display_name: str | None = Field(default=None, min_length=1, max_length=255)
    dataset_id: str = Field(min_length=1, max_length=255)
    # `per_entity` (v2) is its own word on purpose: code that adds groups up to check a total must not treat "average items per order" as a plain average or sum.
    aggregation: Literal["sum", "average", "count", "count_distinct", "min", "max", "ratio", "per_entity", "weighted_percentile"]
    measure_field_id: str | None = Field(default=None, max_length=255)
    numerator_metric_id: str | None = Field(default=None, max_length=255)
    denominator_metric_id: str | None = Field(default=None, max_length=255)
    grain: SemanticGrain
    required_filter_ids: list[str] = Field(default_factory=list)
    certification: Literal["certified", "candidate"] = "candidate"
    owner_ids: list[str] = Field(min_length=1)
    unit: SemanticUnit | None = None
    per_entity: SemanticPerEntity | None = None
    weighted_percentile: SemanticWeightedPercentile | None = None
    change_rule: SemanticChangeRule | None = None

    @model_validator(mode="after")
    def validate_formula_shape(self) -> "SemanticMetric":
        if (self.aggregation == "weighted_percentile") != (self.weighted_percentile is not None):
            raise ValueError("aggregation weighted_percentile and the weighted_percentile block go together")
        if (self.aggregation == "per_entity") != (self.per_entity is not None):
            raise ValueError("aggregation per_entity and the per_entity block go together")
        if self.per_entity is not None:
            if self.numerator_metric_id or self.denominator_metric_id:
                raise ValueError("per_entity metrics cannot reference numerator or denominator metrics")
            if (self.per_entity.inner_aggregation == "count") == bool(self.measure_field_id):
                raise ValueError("per_entity metrics take measure_field_id unless the inner aggregation is count")
        elif self.aggregation == "ratio":
            if not self.numerator_metric_id or not self.denominator_metric_id:
                raise ValueError("ratio metrics require numerator_metric_id and denominator_metric_id")
            if self.measure_field_id:
                raise ValueError("ratio metrics cannot define measure_field_id")
        elif self.aggregation == "count":
            if self.numerator_metric_id or self.denominator_metric_id:
                raise ValueError("count metrics cannot reference numerator or denominator metrics")
        elif self.aggregation == "count_distinct" and not self.measure_field_id:
            raise ValueError("count_distinct metrics require measure_field_id")
        elif not self.measure_field_id:
            raise ValueError(f"{self.aggregation} metrics require measure_field_id")
        return self


class SemanticJoinHistory(BaseModel):
    """v2: the joined table keeps history. A row of the `from` side matches the version that was valid at its event time (valid_from <= event < valid_to).
    A version that is still current needs a far-future valid_to: a missing bound matches nothing. The compiler uses such a join only with
    `evidence` showing that no two versions of one key overlap, since an event in both would be counted twice."""

    event_field_id: str = Field(min_length=1, max_length=255)
    valid_from_field_id: str = Field(min_length=1, max_length=255)
    valid_to_field_id: str = Field(min_length=1, max_length=255)


class SemanticJoinEvidence(BaseModel):
    """v2: what profiling the data found about a join's keys (`reference_stack/join_profile.py`). Evidence for a certifier, never a certification.

    "from" is the join's `from` side and "to" its `to` side. A key with any column null is a null key; it matches nothing.
    """

    from_rows: int = Field(ge=0)
    from_distinct_keys: int = Field(ge=0)
    null_key_rows: int = Field(ge=0)  # from-side rows with a null key
    orphan_rows: int = Field(ge=0)  # from-side rows whose key is not on the to side
    to_rows: int = Field(ge=0)
    to_distinct_keys: int = Field(ge=0)
    to_null_key_rows: int = Field(default=0, ge=0)
    overlapping_versions: int | None = Field(default=None, ge=0)  # a history join: pairs of rows of one key whose validity ranges overlap

    @model_serializer(mode="wrap")
    def _omit_unprofiled(self, handler):
        data = handler(self)
        if data.get("overlapping_versions") is None:
            data.pop("overlapping_versions", None)
        return data

    @model_validator(mode="after")
    def _counts_add_up(self) -> "SemanticJoinEvidence":
        if self.null_key_rows + self.orphan_rows > self.from_rows or self.from_distinct_keys > self.from_rows - self.null_key_rows:
            raise ValueError("join evidence counts do not add up on the from side")
        if self.to_distinct_keys > self.to_rows - self.to_null_key_rows:
            raise ValueError("join evidence counts do not add up on the to side")
        return self


class SemanticJoin(BaseModel):
    id: str = Field(min_length=1, max_length=255)
    from_dataset_id: str = Field(min_length=1, max_length=255)
    to_dataset_id: str = Field(min_length=1, max_length=255)
    from_field_ids: list[str] = Field(min_length=1)
    to_field_ids: list[str] = Field(min_length=1)
    cardinality: Literal["one_to_one", "many_to_one", "one_to_many", "many_to_many"]
    approved: bool = False
    # v2. `left` keeps every row of the from side; `inner` is a certified decision to drop the rows with no match.
    join_type: Literal["left", "inner"] = "left"
    role: str | None = Field(default=None, min_length=1, max_length=64)  # what the relationship means when two tables are linked more than one way ("delivery city")
    history: SemanticJoinHistory | None = None
    evidence: SemanticJoinEvidence | None = None

    @model_serializer(mode="wrap")
    def _omit_defaults(self, handler):
        data = handler(self)
        if data.get("join_type") == "left":
            data.pop("join_type")
        for key in ("role", "history", "evidence"):
            if key in data and data[key] is None:
                data.pop(key)
        return data

    @model_validator(mode="after")
    def validate_key_pairs(self) -> "SemanticJoin":
        if len(self.from_field_ids) != len(self.to_field_ids):
            raise ValueError("join field lists must have the same length")
        if self.from_dataset_id == self.to_dataset_id:
            raise ValueError("joins must connect two distinct datasets")
        return self

    def evidence_problems(self, evidence: SemanticJoinEvidence) -> list[str]:
        """Why this evidence does not support the declared cardinality. Empty means it does.

        A side called "one" must hold each key once, or joining to it repeats rows and inflates every total. `many_to_many` claims no such side.
        The to side of a history join holds a key once per version, so what it must show instead is that no two versions overlap.
        """
        problems = []
        if self.history is not None:
            if evidence.overlapping_versions is None:
                problems.append("history_overlap_not_profiled")
            elif evidence.overlapping_versions:
                problems.append("overlapping_versions")
        elif self.cardinality in ("many_to_one", "one_to_one") and evidence.to_rows - evidence.to_null_key_rows > evidence.to_distinct_keys:
            problems.append("duplicate_keys_on_to_side")
        if self.cardinality in ("one_to_many", "one_to_one") and evidence.from_rows - evidence.null_key_rows > evidence.from_distinct_keys:
            problems.append("duplicate_keys_on_from_side")
        return problems


class SemanticTransition(BaseModel):
    """One line of a state rule: an entity that was in `from_state` (None: not there before) and did or did not have an event is now `to_state`."""

    from_state: str | None = Field(default=None, min_length=1, max_length=64)
    active: bool
    to_state: str = Field(min_length=1, max_length=64)


class SemanticStateTransition(BaseModel):
    """v2: a certified mapping from (state before, had an event) to a new state, such as churned or resurrected.

    The state before is read from a table with one row per entity (`previous_entity_field_id`, `previous_state_field_id`). The events are the rows of
    `event_entity_field_id`'s table that pass the question's filters; any number of them is one "had an event". A combination the mapping does
    not list has no new state, and is reported that way rather than guessed.
    """

    id: str = Field(min_length=1, max_length=255)
    previous_entity_field_id: str = Field(min_length=1, max_length=255)
    previous_state_field_id: str = Field(min_length=1, max_length=255)
    event_entity_field_id: str = Field(min_length=1, max_length=255)
    transitions: list[SemanticTransition] = Field(min_length=1, max_length=50)
    owner_ids: list[str] = Field(min_length=1)

    @model_validator(mode="after")
    def _one_answer_per_case(self) -> "SemanticStateTransition":
        cases = [(t.from_state, t.active) for t in self.transitions]
        if len(cases) != len(set(cases)):
            raise ValueError("a state transition maps each (from_state, active) case once")
        if (None, False) in cases:
            raise ValueError("an entity that was not there before and had no event does not exist")
        return self


class SemanticFilter(BaseModel):
    id: str = Field(min_length=1, max_length=255)
    dataset_id: str = Field(min_length=1, max_length=255)
    field_id: str = Field(min_length=1, max_length=255)
    operator: Literal["equals", "not_equals", "in", "not_in", "greater_than", "less_than"]
    value_source: Literal["literal", "request_context", "identity_claim"]
    literal_value: bool | int | float | str | list[bool | int | float | str] | None = None

    @model_validator(mode="after")
    def validate_value_source(self) -> "SemanticFilter":
        if self.value_source == "literal" and self.literal_value is None:
            raise ValueError("literal filters require literal_value")
        if self.value_source != "literal" and self.literal_value is not None:
            raise ValueError("context and identity filters cannot define literal_value")
        return self


class SemanticPolicy(BaseModel):
    id: str = Field(min_length=1, max_length=255)
    target_ids: list[str] = Field(min_length=1)
    classification: Literal["public", "internal", "confidential", "restricted"]
    allowed_purposes: list[str] = Field(min_length=1)
    required_filter_ids: list[str] = Field(default_factory=list)
    owner_ids: list[str] = Field(min_length=1)
    # Groups entitled to confidential or restricted targets. Membership in *any* group used to be enough; now it must be one of these.
    allowed_groups: list[str] = Field(default_factory=list)


class SemanticContract(BaseModel):
    """A self-contained, cross-reference-validated semantic contract version."""

    # The format version, not the contract's own `version`. A document that does not state it is a v1 document.
    contract_version: Literal["v1", "v2"] = "v1"
    id: str = Field(min_length=1, max_length=255)
    tenant_id: str = Field(min_length=1, max_length=255)
    domain: str = Field(min_length=1, max_length=255)
    version: str = Field(min_length=1, max_length=255)
    owners: list[SemanticOwner] = Field(min_length=1)
    datasets: list[SemanticDataset] = Field(min_length=1)
    fields: list[SemanticField] = Field(min_length=1)
    entities: list[SemanticEntity] = Field(default_factory=list)
    dimensions: list[SemanticDimension] = Field(default_factory=list)
    metrics: list[SemanticMetric] = Field(default_factory=list)
    joins: list[SemanticJoin] = Field(default_factory=list)
    filters: list[SemanticFilter] = Field(default_factory=list)
    policies: list[SemanticPolicy] = Field(default_factory=list)
    state_transitions: list[SemanticStateTransition] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @model_serializer(mode="wrap")
    def _omit_no_transitions(self, handler):
        data = handler(self)
        if not data.get("state_transitions", True):  # left out when empty, so a contract without any hashes as before
            data.pop("state_transitions")
        return data

    @model_validator(mode="after")
    def validate_references(self) -> "SemanticContract":
        owner_ids = _unique_ids("owner", self.owners)
        dataset_ids = _unique_ids("dataset", self.datasets)
        field_ids = _unique_ids("field", self.fields)
        entity_ids = _unique_ids("entity", self.entities)
        dimension_ids = _unique_ids("dimension", self.dimensions)
        metric_ids = _unique_ids("metric", self.metrics)
        _unique_ids("join", self.joins)
        filter_ids = _unique_ids("filter", self.filters)
        _unique_ids("policy", self.policies)
        _require_unique_semantic_asset_ids(
            self.datasets, self.fields, self.entities, self.dimensions, self.metrics
        )

        for dataset in self.datasets:
            _require_references("dataset owner", dataset.owner_ids, owner_ids)
        for field in self.fields:
            _require_references("field dataset", [field.dataset_id], dataset_ids)
        for entity in self.entities:
            _require_references("entity dataset", [entity.dataset_id], dataset_ids)
            _require_references("entity owner", entity.owner_ids, owner_ids)
            _require_fields_for_dataset("entity grain", entity.grain.key_field_ids, field_ids, self.fields, entity.dataset_id)
        for dimension in self.dimensions:
            _require_references("dimension dataset", [dimension.dataset_id], dataset_ids)
            _require_references("dimension field", [dimension.field_id], field_ids)
            _require_references("dimension owner", dimension.owner_ids, owner_ids)
            _require_fields_for_dataset("dimension", [dimension.field_id], field_ids, self.fields, dimension.dataset_id)
            if dimension.entity_id:
                _require_references("dimension entity", [dimension.entity_id], entity_ids)
                entity = _find_by_id(self.entities, dimension.entity_id)
                if entity.dataset_id != dimension.dataset_id:
                    raise ValueError("dimension entity must belong to the dimension dataset")
        for metric in self.metrics:
            _require_references("metric dataset", [metric.dataset_id], dataset_ids)
            _require_references("metric owner", metric.owner_ids, owner_ids)
            _require_references("metric filter", metric.required_filter_ids, filter_ids)
            _require_fields_for_dataset("metric grain", metric.grain.key_field_ids, field_ids, self.fields, metric.dataset_id)
            if metric.measure_field_id:
                _require_fields_for_dataset("metric measure", [metric.measure_field_id], field_ids, self.fields, metric.dataset_id)
            if metric.per_entity:
                _require_fields_for_dataset("metric per_entity", [metric.per_entity.entity_field_id], field_ids, self.fields, metric.dataset_id)
            if metric.weighted_percentile:
                weight = metric.weighted_percentile.weight_field_id
                _require_fields_for_dataset("metric weight", [weight], field_ids, self.fields, metric.dataset_id)
                if _find_by_id(self.fields, weight).data_type != "integer":
                    raise ValueError("a percentile weight is a count of times, so it must be an integer field")
                if _find_by_id(self.fields, metric.measure_field_id).data_type not in ("integer", "decimal"):
                    raise ValueError("a percentile is taken of a numeric field")
            if metric.aggregation == "ratio":
                _require_references("ratio numerator", [metric.numerator_metric_id], metric_ids)
                _require_references("ratio denominator", [metric.denominator_metric_id], metric_ids)
        for join in self.joins:
            _require_references("join source dataset", [join.from_dataset_id], dataset_ids)
            _require_references("join target dataset", [join.to_dataset_id], dataset_ids)
            _require_fields_for_dataset("join source", join.from_field_ids, field_ids, self.fields, join.from_dataset_id)
            _require_fields_for_dataset("join target", join.to_field_ids, field_ids, self.fields, join.to_dataset_id)
            if join.history:
                _require_fields_for_dataset("join history event", [join.history.event_field_id], field_ids, self.fields, join.from_dataset_id)
                bounds = [join.history.valid_from_field_id, join.history.valid_to_field_id]
                _require_fields_for_dataset("join history validity", bounds, field_ids, self.fields, join.to_dataset_id)
                if len(set(bounds)) != 2:
                    raise ValueError("join history needs two different validity fields")
                if any(_find_by_id(self.fields, i).data_type not in ("date", "timestamp") for i in [join.history.event_field_id, *bounds]):
                    raise ValueError("join history fields must be dates or timestamps")
        for semantic_filter in self.filters:
            _require_references("filter dataset", [semantic_filter.dataset_id], dataset_ids)
            _require_fields_for_dataset("filter", [semantic_filter.field_id], field_ids, self.fields, semantic_filter.dataset_id)
        _unique_ids("state transition", self.state_transitions)
        for rule in self.state_transitions:
            _require_references("state transition owner", rule.owner_ids, owner_ids)
            _require_references("state transition field", [rule.previous_entity_field_id, rule.previous_state_field_id, rule.event_entity_field_id], field_ids)
            if _find_by_id(self.fields, rule.previous_entity_field_id).dataset_id != _find_by_id(self.fields, rule.previous_state_field_id).dataset_id:
                raise ValueError("the previous entity and its state must be on the same dataset")
        _check_term_rules(self)
        _check_format_version(self)
        target_ids = dataset_ids | field_ids | entity_ids | dimension_ids | metric_ids
        for policy in self.policies:
            _require_references("policy target", policy.target_ids, target_ids)
            _require_references("policy filter", policy.required_filter_ids, filter_ids)
            _require_references("policy owner", policy.owner_ids, owner_ids)
        return self


def _check_format_version(contract: "SemanticContract") -> None:
    if contract.contract_version != "v1":
        return
    used = [f"dataset {d.id}: kind" for d in contract.datasets if d.kind]
    used += [f"metric {m.id}: per_entity" for m in contract.metrics if m.per_entity]
    used += [f"metric {m.id}: weighted_percentile" for m in contract.metrics if m.weighted_percentile]
    used += [f"metric {m.id}: change_rule" for m in contract.metrics if m.change_rule]
    used += [f"state transition {t.id}" for t in contract.state_transitions]
    used += [f"join {j.id}: join_type, role, history or evidence" for j in contract.joins if j.join_type != "left" or j.role or j.history or j.evidence]
    if used:
        raise ValueError(f"these fields need contract_version v2: {'; '.join(used)}")


def _check_term_rules(contract: "SemanticContract") -> None:
    """Rules across objects: a business word must name one thing in a kind, and must not be a whole-word part of another thing's name.

    Only explicit words (a display name or a synonym) are checked against the other objects' names. The ids of existing contracts
    already overlap in places (a `revenue` metric beside `revenue_per_order`), and that is left as certified.
    """
    kinds: dict[str, list[tuple[str, list[tuple[str, bool]]]]] = {}
    for kind, items in (("dataset", contract.datasets), ("metric", contract.metrics), ("dimension", contract.dimensions), ("field", contract.fields)):
        rows = []
        for item in items:
            terms = [(normalize_term(item.id), False)]
            if kind in ("metric", "dimension") and item.display_name:  # a dataset's display name predates this rule and stays as certified
                terms.append((normalize_term(item.display_name), True))
            terms += [(normalize_term(v), True) for v in item.synonyms]
            rows.append((item.id, [t for t in terms if t[0]]))
        kinds[kind] = rows
    all_ids = {normalize_term(i) for rows in kinds.values() for i, _ in rows}
    for kind, rows in kinds.items():
        for index, (item_id, terms) in enumerate(rows):
            own_id = normalize_term(item_id)
            for term, explicit in terms:
                if explicit and term != own_id and term in all_ids - {own_id}:
                    raise ValueError("synonym_is_another_id")
            for other_id, other_terms in rows[index + 1 :]:
                for term, explicit in terms:
                    for other, other_explicit in other_terms:
                        if (explicit or other_explicit) and (contains_phrase(term, other) or contains_phrase(other, term)):
                            raise ValueError("synonym_overlaps_another_term")


class SemanticRegistryDocument(BaseModel):
    """A Git-tracked semantic contract with its registry lifecycle state."""

    lifecycle: Literal["draft", "certified", "deprecated"]
    contract: SemanticContract


def _unique_ids(kind: str, values: list[BaseModel]) -> set[str]:
    ids = [value.id for value in values]
    if len(ids) != len(set(ids)):
        raise ValueError(f"duplicate {kind} IDs are not allowed")
    return set(ids)


def _require_references(kind: str, references: list[str | None], valid_ids: set[str]) -> None:
    missing = sorted(reference for reference in references if reference and reference not in valid_ids)
    if missing:
        raise ValueError(f"unknown {kind} reference(s): {', '.join(missing)}")


def _require_unique_semantic_asset_ids(*groups: list[BaseModel]) -> None:
    ids = [value.id for group in groups for value in group]
    if len(ids) != len(set(ids)):
        raise ValueError("semantic asset IDs must be unique across asset types")


def _require_fields_for_dataset(
    kind: str,
    references: list[str],
    field_ids: set[str],
    fields: list[SemanticField],
    dataset_id: str,
) -> None:
    _require_references(kind, references, field_ids)
    for reference in references:
        field = _find_by_id(fields, reference)
        if field.dataset_id != dataset_id:
            raise ValueError(f"{kind} field {reference} must belong to dataset {dataset_id}")


def _find_by_id(values: list[BaseModel], identifier: str) -> BaseModel:
    return next(value for value in values if value.id == identifier)
