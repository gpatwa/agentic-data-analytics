"""The certified `cuisine` dimension was withdrawn on 2026-11-28 (owner's decision): it read the order-level column that carries planted spelling drift and gave counts 10 to 30 times too few."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

SERVICE = Path(__file__).resolve().parent.parent
FILES = {
    "semantic_registry_synthetic/contracts/food-delivery-orders-current-v1.json": ("cuisine",),
    "semantic_registry_synthetic_usd/contracts/food-delivery-orders-usd-gross-v1.json": ("cuisine",),
    "semantic_registry_synthetic_combined/contracts/food-delivery-synthetic-views-v1.json": ("cuisine", "usd_cuisine"),
}


@pytest.mark.parametrize("path", list(FILES))
def test_no_certified_synthetic_contract_offers_cuisine_and_each_says_why(path):
    doc = json.loads((SERVICE / path).read_text())
    c = doc["contract"]
    assert doc["lifecycle"] == "certified" and c["version"] == "2026-11-28"
    assert not any("cuisine" in d["id"] for d in c["dimensions"]) and not any("cuisine" in f["id"] for f in c["fields"])  # neither the dimension nor its field
    withdrawn = c["metadata"]["certification"]["withdrawn_dimensions"]
    assert set(withdrawn) == set(FILES[path]) and all("spelling drift" in why for why in withdrawn.values())
    assert "withdraw_cuisine_dimension" in c["metadata"]["certification"]["status"]


def test_the_other_dimensions_and_every_metric_are_untouched():
    cur = json.loads((SERVICE / "semantic_registry_synthetic/contracts/food-delivery-orders-current-v1.json").read_text())["contract"]
    assert [d["id"] for d in cur["dimensions"]] == ["order_ts", "city", "country", "platform", "status", "payment_method", "currency"]
    assert [m["id"] for m in cur["metrics"]] == ["order_count"]
    usd = json.loads((SERVICE / "semantic_registry_synthetic_usd/contracts/food-delivery-orders-usd-gross-v1.json").read_text())["contract"]
    assert {m["id"] for m in usd["metrics"]} == {"order_count", "gross_order_value", "gross_subtotal", "delivery_fee_total", "service_fee_total", "discount_total"}


def test_a_question_about_cuisine_is_refused_by_the_certified_contract(tmp_path):
    from reference_stack import e2e_duckdb as e
    from reference_stack import e2e_synthetic as syn
    from reference_stack.synthetic.config import GeneratorConfig
    from reference_stack.synthetic.food_delivery import generate

    generate(GeneratorConfig(tier="T"), tmp_path / "gen")
    ds = syn.build_certified(tmp_path / "gen", tmp_path / "prep")
    reply = {"dataset_id": "orders_current", "metrics": [{"metric_id": "order_count"}], "semantic_contract": {"contract_id": "food-delivery-orders-current", "contract_version": "2026-11-28"},
             "group_by": [{"dimension_id": "cuisine"}]}
    res = {r["id"]: r for r in e.score(ds, {"A17": reply}, cost_cap=1e9, confirm="habitual")}
    assert res["A17"]["status"] != "correct" and res["A17"]["status"] != "wrong_answer"  # a stale intent naming the withdrawn dimension is not answered with a wrong number
