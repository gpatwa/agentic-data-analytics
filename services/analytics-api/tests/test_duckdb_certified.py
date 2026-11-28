"""The two contracts certified for DuckDB on 2026-11-28: the synthetic orders_clean contract and the Online Retail II contract. They run through the governed path with the profiled value lists."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest
from reference_stack import e2e_duckdb as e
from reference_stack import e2e_online_retail as retail
from reference_stack import e2e_synthetic as syn
from reference_stack import online_retail_contract as orc
from reference_stack import orders_clean_contract as occ

from packages.platform_contracts.semantic import SemanticRegistryDocument

SERVICE = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def tier_s(tmp_path_factory):
    from reference_stack.synthetic.config import GeneratorConfig
    from reference_stack.synthetic.food_delivery import generate

    out = tmp_path_factory.mktemp("tier_s")
    generate(GeneratorConfig(tier="S"), out)
    return out


def test_the_certified_clean_contract_equals_what_the_builder_produces_from_tier_s(tier_s, tmp_path):
    assert occ.CERTIFIED.read_text() == occ.render(tier_s, tmp_path / "prep")
    c = json.loads(occ.CERTIFIED.read_text())
    assert c["lifecycle"] == "certified" and c["contract"]["version"] == "2026-11-28" and "duckdb_complete_certifications" in c["contract"]["metadata"]["certification"]["status"]


def test_the_clean_contract_lists_twelve_cuisines_and_no_restricted_or_dirty_field(tier_s, tmp_path):
    doc = occ.build(tier_s, tmp_path / "prep")
    fields = {f.physical_name: f for f in doc.contract.fields}
    assert len(fields["cuisine"].known_values) == 12 and "Pizza" in fields["cuisine"].known_values and len(fields["city"].known_values) == 40
    for restricted in ("customer_id", "customer_email", "courier_phone", "delivery_address"):
        assert fields[restricted].classification == "restricted" and not fields[restricted].known_values
    evidence = doc.contract.metadata["certification"]["profiling_evidence"]
    assert evidence["orders.cuisine"]["listed"] is True and all(v["listed"] for v in evidence.values())


def rebind(reply, version):
    """The recorded replies name the draft's version; the certified contract has its own. Only that string is rewritten."""
    reply = json.loads(json.dumps(reply))
    if "semantic_contract" in reply:
        reply["semantic_contract"]["contract_version"] = version
    return reply


def test_the_certified_clean_contract_answers_orders_for_pizza_correctly_whatever_the_casing_the_model_guessed(tier_s, tmp_path):
    ds = syn.build(tier_s, tmp_path / "prep")
    doc = occ.build(tier_s, tmp_path / "prep2")
    ds = e.Dataset(ds.name, doc, ds.sources, ds.cases, True, ds.note, ds.tolerance)
    replies = json.loads((SERVICE / "reference_stack/e2e_recorded/synthetic_replies.json").read_text())
    want = {c.id: c for c in ds.cases}["A17"]
    for spelling in ("Pizza", "pizza", "PIZZA", " pizza "):
        reply = rebind(replies["A17"], "2026-11-28")
        reply["filters"][0]["values"] = [spelling]
        got = {r["id"]: r for r in e.score(ds, {"A17": reply}, cost_cap=1e9, confirm="careful")}["A17"]
        assert got["status"] == "correct", (spelling, got, want.key)


def test_the_certified_clean_contract_refuses_a_cuisine_it_does_not_have(tier_s, tmp_path):
    ds = syn.build(tier_s, tmp_path / "prep")
    ds = e.Dataset(ds.name, occ.build(tier_s, tmp_path / "prep2"), ds.sources, ds.cases, True, ds.note, ds.tolerance)
    reply = rebind(json.loads((SERVICE / "reference_stack/e2e_recorded/synthetic_replies.json").read_text())["A17"], "2026-11-28")
    reply["filters"][0]["values"] = ["Klingon"]
    env = e.Env(ds, tmp_path / "env", {"A17": reply}, cost_cap=1e9, confirm="habitual")
    out = env.ask(next(c for c in ds.cases if c.id == "A17"))["outcome"]
    assert out["outcome"] == "refuse" and "known values" in out["explanation"]


def test_the_certified_retail_contract_has_the_reviewed_decisions_in_it():
    doc = SemanticRegistryDocument.model_validate_json((orc.CERTIFIED).read_text())
    c = doc.contract
    assert doc.lifecycle == "certified" and c.version == "2026-11-28" and c.tenant_id == "retail"
    ids = {m.id for m in c.metrics}
    assert {"sales_amount", "goods_sales", "average_invoice_value", "sales_invoices", "cancellation_amount"} <= ids
    assert not any("revenue" in (m.display_name or "").lower() or "revenue" in m.id for m in c.metrics) and not any(m.synonyms for m in c.metrics)  # "revenue" is not defined
    goods = next(f for f in c.filters if f.id == "merchandise_lines")
    assert list(goods.literal_value) == list(retail.NON_MERCHANDISE) and c.metadata["certification"]["non_merchandise_stock_codes"] == list(retail.NON_MERCHANDISE)
    assert next(f for f in c.fields if f.id == "lines.customer_id").classification == "restricted"
    assert next(f for f in c.fields if f.id == "lines.country").known_values and len(next(f for f in c.fields if f.id == "lines.country").known_values) == 43
    avg = next(m for m in c.metrics if m.id == "average_invoice_value")
    notes = c.metadata["certification"]["metric_notes"]
    assert avg.aggregation == "ratio" and "Postage" in notes["average_invoice_value"] and "gift vouchers" in notes["goods_sales"]


def test_the_certified_retail_contract_runs_goods_sales_and_the_ratio_on_small_data(tmp_path):
    import duckdb

    p = tmp_path / "online_retail_ii.parquet"
    duckdb.connect().execute(f"""COPY (SELECT * FROM (VALUES
        (1, 'A1', '85123A', 'x', 2, TIMESTAMP '2010-12-01', CAST(5.0 AS DECIMAL(12,4)), 'C1', 'Germany', CAST(10.0 AS DECIMAL(16,4)), false, 's'),
        (2, 'A1', 'POST', 'postage', 1, TIMESTAMP '2010-12-01', CAST(5.0 AS DECIMAL(12,4)), 'C1', 'Germany', CAST(5.0 AS DECIMAL(16,4)), false, 's'),
        (3, 'A2', '22423', 'y', 3, TIMESTAMP '2010-12-02', CAST(10.0 AS DECIMAL(12,4)), 'C2', 'France', CAST(30.0 AS DECIMAL(16,4)), false, 's')
        ) v(row_id, invoice_no, stock_code, description, quantity, invoice_ts, unit_price, customer_id, country, line_amount, is_cancellation, source_sheet))
        TO '{p.as_posix()}' (FORMAT PARQUET)""")
    doc = SemanticRegistryDocument.model_validate_json(orc.CERTIFIED.read_text())
    ds = e.Dataset("retail", doc, {"online_retail_ii": p}, (e.Case("G", "What are our goods sales?", "answer", Decimal("40")), e.Case("V", "What is the average invoice value?", "answer", Decimal("22.5"))), True)
    ref = {"semantic_contract": {"contract_id": "online-retail-ii", "contract_version": "2026-11-28"}, "dataset_id": "lines"}
    replies = {"G": {**ref, "metrics": [{"metric_id": "goods_sales"}]}, "V": {**ref, "metrics": [{"metric_id": "average_invoice_value"}]}}
    res = {r["id"]: r for r in e.score(ds, replies, cost_cap=1e9, confirm="careful")}
    assert res["G"]["status"] == "correct" and res["V"]["status"] == "correct", res  # postage is left out of goods (10 + 30); the average includes it ((10 + 5 + 30) / 2 invoices)
