"""Contract format v2 (modelling more than one table): the new fields, v1 unchanged, and join profiling with counts worked out in plain Python."""

from __future__ import annotations

import json
from pathlib import Path

import duckdb
import pytest
from pydantic import ValidationError
from reference_stack import join_profile

from packages.platform_contracts.semantic import (
    SEMANTIC_CONTRACT_VERSION,
    SemanticContract,
    SemanticJoinEvidence,
    SemanticRegistryDocument,
)

SERVICE = Path(__file__).resolve().parent.parent
REGISTRY_FILES = sorted(p for p in SERVICE.glob("semantic_registry*/**/*.json") if "contract" in json.loads(p.read_text()))


@pytest.mark.parametrize("path", REGISTRY_FILES, ids=lambda p: str(p.relative_to(SERVICE)))
def test_every_contract_file_in_the_repository_loads_and_dumps_without_any_new_field(path):
    raw = json.loads(path.read_text())
    doc = SemanticRegistryDocument.model_validate(raw)
    assert doc.contract.contract_version == "v1"
    dumped = doc.model_dump(mode="json")["contract"]
    assert not any("kind" in d for d in dumped["datasets"])
    assert not any("per_entity" in m for m in dumped["metrics"])
    assert not any({"join_type", "role", "history", "evidence"} & set(j) for j in dumped["joins"])
    for before, after in zip(raw["contract"].get("joins", []), dumped["joins"], strict=True):
        assert after == before


def test_the_certified_files_are_all_covered():
    assert len([p for p in REGISTRY_FILES if "semantic_registry_drafts" not in str(p)]) >= 12


def contract(version: str = "v2") -> dict:
    owner = ["team"]

    def dataset(i):
        return {"id": i, "display_name": i, "source_asset_id": i, "physical_name": i, "description": i, "owner_ids": owner}

    def field(i, data_type="integer"):
        d, name = i.split(".")
        return {"id": i, "dataset_id": d, "physical_name": name, "data_type": data_type}

    return {
        "contract_version": version,
        "id": "shop",
        "tenant_id": "tenant-a",
        "domain": "shop",
        "version": "draft-1",
        "owners": [{"id": "team", "display_name": "Team", "owner_type": "team"}],
        "datasets": [dataset("items"), dataset("orders")],
        "fields": [field("items.item_row"), field("items.order_id"), field("items.quantity"), field("orders.order_id"), field("orders.ordered_at", "timestamp"),
                   field("orders.valid_from", "date"), field("orders.valid_to", "date"), field("items.sold_at", "timestamp")],
        "metrics": [{"id": "units", "dataset_id": "items", "aggregation": "sum", "measure_field_id": "items.quantity",
                     "grain": {"kind": "row", "key_field_ids": ["items.item_row"]}, "owner_ids": owner}],
        "joins": [{"id": "items_orders", "from_dataset_id": "items", "to_dataset_id": "orders", "from_field_ids": ["items.order_id"],
                   "to_field_ids": ["orders.order_id"], "cardinality": "many_to_one", "approved": True}],
    }


EVIDENCE = {"from_rows": 5, "from_distinct_keys": 3, "null_key_rows": 1, "orphan_rows": 1, "to_rows": 2, "to_distinct_keys": 2}
HISTORY = {"event_field_id": "items.sold_at", "valid_from_field_id": "orders.valid_from", "valid_to_field_id": "orders.valid_to"}
PER_ORDER = {"entity_field_id": "items.order_id", "inner_aggregation": "sum", "outer_aggregation": "average"}


def per_entity_metric(**changes):
    metric = {"id": "units_per_order", "dataset_id": "items", "aggregation": "per_entity", "measure_field_id": "items.quantity", "per_entity": dict(PER_ORDER),
              "grain": {"kind": "order", "key_field_ids": ["items.order_id"]}, "owner_ids": ["team"]}
    return {**metric, **changes}


def full_v2() -> dict:
    c = contract()
    c["datasets"][0]["kind"] = "fact"
    c["datasets"][1]["kind"] = "dimension"
    c["joins"][0].update(join_type="inner", role="order of the line", history=dict(HISTORY), evidence=dict(EVIDENCE))
    c["metrics"].append(per_entity_metric())
    return c


def test_the_current_format_is_v2_and_a_document_that_states_none_is_v1():
    assert SEMANTIC_CONTRACT_VERSION == "v2"
    raw = contract()
    del raw["contract_version"]
    assert SemanticContract.model_validate(raw).contract_version == "v1"
    with pytest.raises(ValidationError):
        SemanticContract.model_validate(contract("v3"))


def test_every_new_field_validates_and_round_trips():
    c = SemanticContract.model_validate(full_v2())
    assert c.datasets[0].kind == "fact" and c.joins[0].join_type == "inner" and c.joins[0].history.event_field_id == "items.sold_at"
    assert c.metrics[1].per_entity.outer_aggregation == "average"
    assert SemanticContract.model_validate(c.model_dump(mode="json")) == c


def test_a_join_is_left_unless_it_says_otherwise_and_new_fields_are_optional():
    c = SemanticContract.model_validate(contract())
    assert c.joins[0].join_type == "left" and c.joins[0].evidence is None and c.datasets[0].kind is None


@pytest.mark.parametrize(
    "mutate",
    [
        lambda c: c["datasets"][0].update(kind="fact"),
        lambda c: c["joins"][0].update(join_type="inner"),
        lambda c: c["joins"][0].update(role="r"),
        lambda c: c["joins"][0].update(history=dict(HISTORY)),
        lambda c: c["joins"][0].update(evidence=dict(EVIDENCE)),
        lambda c: c["metrics"].append(per_entity_metric()),
    ],
    ids=["kind", "join_type", "role", "history", "evidence", "per_entity"],
)
def test_a_v1_document_cannot_use_the_new_fields(mutate):
    raw = contract("v1")
    mutate(raw)
    with pytest.raises(ValidationError, match="need contract_version v2"):
        SemanticContract.model_validate(raw)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda c: c["datasets"][0].update(kind="table"),
        lambda c: c["joins"][0].update(join_type="full"),
        lambda c: c["joins"][0].update(role=""),
        lambda c: c["joins"][0].update(history={"event_field_id": "items.sold_at"}),
        lambda c: c["joins"][0].update(history={**HISTORY, "event_field_id": "orders.ordered_at"}),  # the event is on the from side
        lambda c: c["joins"][0].update(history={**HISTORY, "valid_to_field_id": "orders.valid_from"}),
        lambda c: c["joins"][0].update(history={**HISTORY, "event_field_id": "items.quantity"}),  # not a time
        lambda c: c["joins"][0].update(evidence={**EVIDENCE, "orphan_rows": -1}),
        lambda c: c["joins"][0].update(evidence={**EVIDENCE, "to_distinct_keys": 3}),
        lambda c: c["metrics"].append(per_entity_metric(per_entity={**PER_ORDER, "outer_aggregation": "count"})),
        lambda c: c["metrics"].append(per_entity_metric(per_entity={**PER_ORDER, "inner_aggregation": "median"})),
        lambda c: c["metrics"].append(per_entity_metric(per_entity={**PER_ORDER, "entity_field_id": "orders.order_id"})),  # another table
        lambda c: c["metrics"].append(per_entity_metric(per_entity=None)),
        lambda c: c["metrics"].append(per_entity_metric(aggregation="average")),
        lambda c: c["metrics"].append(per_entity_metric(measure_field_id=None)),
        lambda c: c["metrics"].append(per_entity_metric(per_entity={**PER_ORDER, "inner_aggregation": "count"})),  # counting rows takes no measure
        lambda c: c["metrics"].append(per_entity_metric(numerator_metric_id="units")),
    ],
)
def test_bad_values_are_refused(mutate):
    raw = contract()
    mutate(raw)
    with pytest.raises(ValidationError):
        SemanticContract.model_validate(raw)


def test_counting_rows_per_entity_needs_no_measure():
    raw = contract()
    raw["metrics"].append(per_entity_metric(measure_field_id=None, per_entity={**PER_ORDER, "inner_aggregation": "count"}))
    SemanticContract.model_validate(raw)


# --- profiling -------------------------------------------------------------------------------------------------------------------------------------

ORDER_KEYS = [1, 2, 3, 4]
ITEM_KEYS = [1, 1, 1, 2, 2, 3, 9, 9, None]  # three lines of order 1, two of order 2, two lines of an order that does not exist, one with no order id


def write(directory: Path, name: str, keys: list, extra: str = "0 AS quantity") -> Path:
    path = directory / f"{name}.parquet"
    values = ", ".join("(NULL::INTEGER)" if k is None else f"({k})" for k in keys)
    duckdb.connect().execute(f"COPY (SELECT order_id, {extra} FROM (VALUES {values}) v(order_id)) TO '{path.as_posix()}' (FORMAT PARQUET)")
    return path


def profiled(tmp_path, order_keys=ORDER_KEYS, cardinality="many_to_one"):
    raw = contract()
    raw["joins"][0]["cardinality"] = cardinality
    c = SemanticContract.model_validate(raw)
    sources = {"items": write(tmp_path, "items", ITEM_KEYS), "orders": write(tmp_path, "orders", order_keys)}
    return c.joins[0], join_profile.profile(c, sources)["items_orders"]


def test_profiling_gives_the_numbers_plain_python_gives(tmp_path):
    join, evidence = profiled(tmp_path)
    keyed = [k for k in ITEM_KEYS if k is not None]
    assert evidence == SemanticJoinEvidence(
        from_rows=len(ITEM_KEYS),
        from_distinct_keys=len(set(keyed)),
        null_key_rows=ITEM_KEYS.count(None),
        orphan_rows=sum(1 for k in keyed if k not in ORDER_KEYS),
        to_rows=len(ORDER_KEYS),
        to_distinct_keys=len(set(ORDER_KEYS)),
        to_null_key_rows=0,
    )
    assert (evidence.orphan_rows, evidence.null_key_rows) == (2, 1)
    assert join_profile.certifiable(join, evidence)  # orphans and null keys do not block: a left join keeps those rows


def test_a_duplicate_key_on_the_one_side_is_not_certifiable(tmp_path):
    join, evidence = profiled(tmp_path, order_keys=[1, 2, 2, 3])
    assert (evidence.to_rows, evidence.to_distinct_keys) == (4, 3)
    assert not join_profile.certifiable(join, evidence)
    assert join.evidence_problems(evidence) == ["duplicate_keys_on_to_side"]


def test_a_null_key_on_the_one_side_is_not_a_duplicate(tmp_path):
    join, evidence = profiled(tmp_path, order_keys=[1, 2, 3, None, None])
    assert evidence.to_null_key_rows == 2 and join_profile.certifiable(join, evidence)


def test_one_to_one_needs_both_sides_unique_and_no_evidence_is_never_certifiable(tmp_path):
    join, evidence = profiled(tmp_path, cardinality="one_to_one")
    assert not join_profile.certifiable(join, evidence)
    assert join.evidence_problems(evidence) == ["duplicate_keys_on_from_side"]
    assert not join_profile.certifiable(join, None)


def test_a_history_join_is_not_certifiable_from_key_counts_alone(tmp_path):
    _, evidence = profiled(tmp_path)
    history_join = SemanticContract.model_validate(full_v2()).joins[0]
    assert not join_profile.certifiable(history_join, evidence)


def test_a_composite_key_is_matched_on_every_column(tmp_path):
    raw = contract()
    raw["joins"][0].update(from_field_ids=["items.order_id", "items.quantity"], to_field_ids=["orders.order_id", "orders.order_id"])
    c = SemanticContract.model_validate(raw)
    sources = {"items": write(tmp_path, "items", [1, 2], "1 AS quantity"), "orders": write(tmp_path, "orders", [1, 2])}
    evidence = join_profile.profile(c, sources)["items_orders"]
    assert (evidence.from_rows, evidence.orphan_rows) == (2, 1)  # (1, 1) matches (1, 1); (2, 1) matches nothing
