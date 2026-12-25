"""A metric may state its unit; absent means unstated and the contract hashes and dumps exactly as before."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from packages.platform_contracts.semantic import SemanticRegistryDocument, SemanticUnit

CERTIFIED = Path(__file__).resolve().parent.parent / "semantic_registry_online_retail/contracts/online-retail-ii-v1.json"


def test_the_certified_contract_has_no_unit_and_dumps_unchanged():
    raw = json.loads(CERTIFIED.read_text())
    doc = SemanticRegistryDocument.model_validate(raw)
    assert all(m.unit is None for m in doc.contract.metrics)
    assert doc.model_dump(mode="json") == raw


def test_a_draft_with_units_validates_and_round_trips():
    raw = json.loads(CERTIFIED.read_text())
    for m in raw["contract"]["metrics"]:
        m["unit"] = {"kind": "currency", "code": "GBP"} if m["id"] == "sales_amount" else {"kind": "count", "label": "things"}
    doc = SemanticRegistryDocument.model_validate(raw)
    assert doc.contract.metrics[0].unit is not None
    assert SemanticRegistryDocument.model_validate(doc.model_dump(mode="json")) == doc


@pytest.mark.parametrize(
    "unit",
    [
        {"kind": "currency"},
        {"kind": "currency", "code": "gbp"},
        {"kind": "count"},
        {"kind": "count", "code": "GBP", "label": "x"},
    ],
)
def test_malformed_units_are_refused(unit):
    with pytest.raises(ValidationError):
        SemanticUnit.model_validate(unit)


def test_version_2026_12_02_differs_from_the_certified_one_only_by_units_and_its_own_notes():
    from reference_stack import online_retail_contract as orc

    v1 = json.loads(orc.CERTIFIED.read_text())
    v2 = json.loads(orc.UNITS_CERTIFIED.read_text())
    assert v2["contract"]["version"] == "2026-12-02" and v1["contract"]["version"] == "2026-11-28" and v2["lifecycle"] == "certified"
    assert all("unit" not in m for m in v1["contract"]["metrics"])
    assert {m["id"]: m["unit"] for m in v2["contract"]["metrics"]} == orc.UNITS
    for m in v2["contract"]["metrics"]:
        del m["unit"]
    for doc in (v1, v2):
        for key in ("version",):
            doc["contract"].pop(key)
        for key in ("status", "scope"):
            doc["contract"]["metadata"]["certification"].pop(key)
    assert v1 == v2


def test_the_answer_evidence_states_the_unit_a_metric_has_and_nothing_for_one_without():
    from types import SimpleNamespace

    from reference_stack import online_retail_contract as orc

    from app.runtime.analyze_service import metric_units

    doc = SemanticRegistryDocument.model_validate_json(orc.UNITS_CERTIFIED.read_text())
    registry = SimpleNamespace(get_certified=lambda cid, ver: doc if (cid, ver) == (doc.contract.id, "2026-12-02") else (_ for _ in ()).throw(LookupError()))
    ref = {"contract_id": doc.contract.id, "contract_version": "2026-12-02"}
    assert metric_units(registry, {"metrics": [{"metric_id": "sales_amount"}], "semantic_contract": ref}) == ({"metric_id": "sales_amount", "kind": "currency", "code": "GBP"},)
    assert metric_units(registry, {"metrics": [{"metric_id": "units_sold"}], "semantic_contract": ref}) == ({"metric_id": "units_sold", "kind": "count", "label": "units"},)
    assert metric_units(registry, {"metrics": [{"metric_id": "sales_amount"}], "semantic_contract": {**ref, "contract_version": "x"}}) == ()
    assert metric_units(registry, None) == ()
