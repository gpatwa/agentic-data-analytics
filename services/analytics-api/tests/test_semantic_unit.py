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
