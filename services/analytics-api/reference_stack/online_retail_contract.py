"""The certified `online-retail-ii` contract, for DuckDB: fixture-3 (goods sales, average invoice value, sales invoices, the product dimension, customer_id restricted) with a profiled
country list, certified on the owner's recorded instruction.

The owner asked for the domain-expert recommendations to be done and said "complete 5" (certify, on DuckDB only) on 2026-11-28 (program file `duckdb_complete_certifications`).
Decisions taken, each a recommendation of the domain-expert review: total sales stays inclusive (it reconciles to invoices); a separate `goods_sales` leaves out the reviewed list of
non-goods stock codes in `NON_MERCHANDISE`; "revenue" is NOT certified (no synonym, no definition) because its meaning is undecided; `average_invoice_value` is certified and says that
postage lines are included; `customer_id` is restricted and the compiler refuses it as a filter or a grouping. Source: Chen, D. (2012). Online Retail II, UCI Machine Learning Repository,
https://doi.org/10.24432/C5CG6D (CC BY 4.0). Version 2026-11-28 states no currency; version 2026-12-02 states GBP on the owner's acceptance of the source's own sentence;
version 2026-12-08 certifies the word "sold" (not a cancellation, quantity and price above zero); version 2026-12-12 makes "sold" goods only (it also
applies the certified merchandise_lines filter)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from packages.platform_contracts.semantic import SemanticRegistryDocument
from reference_stack import e2e_online_retail as retail
from reference_stack import value_lists

SERVICE = Path(__file__).resolve().parent.parent
CERTIFIED = SERVICE / "semantic_registry_online_retail/contracts/online-retail-ii-v1.json"
VERSION = "2026-11-28"
# Version 2026-12-02 adds a unit to every metric (owner: GBP accepted and the new version approved on 2026-12-02, program file
# `retail_currency_gbp` and `retail_units_version`). Version 2026-11-28 stays in the registry unchanged.
UNITS_CERTIFIED = SERVICE / "semantic_registry_online_retail/contracts/online-retail-ii-v2.json"
UNITS_VERSION = "2026-12-02"
GBP = {"kind": "currency", "code": "GBP"}
UNITS = {
    "sales_amount": GBP, "cancellation_amount": GBP, "goods_sales": GBP, "average_invoice_value": GBP,
    "units_sold": {"kind": "count", "label": "units"}, "invoice_lines": {"kind": "count", "label": "invoice lines"},
    "distinct_invoices": {"kind": "count", "label": "invoices"}, "sales_invoices": {"kind": "count", "label": "invoices"},
    "customers": {"kind": "count", "label": "customers"},
}
# Version 2026-12-08 adds the certified word "sold": a sales line (not a cancellation) with a quantity above zero and a price above zero. The
# owner certified it on 2026-12-08 (program file `retail_sold_definition`), adding "price above zero" after a business-analyst agent's review
# (docs/evaluation/sold-definition-review-retail.md). The contract has no unit-price field: with quantity above zero, a price above zero is the
# same as a line amount above zero, so that is the condition. It adds two filters and one term; no metric changes, so units_sold keeps its
# 2026-11-28 definition (sales lines, no quantity rule). Versions 2026-11-28 and 2026-12-02 stay in the registry unchanged.
SOLD_CERTIFIED = SERVICE / "semantic_registry_online_retail/contracts/online-retail-ii-v3.json"
SOLD_VERSION = "2026-12-08"
POSITIVE_QUANTITY = {"id": "positive_quantity", "dataset_id": "lines", "field_id": "lines.quantity", "operator": "greater_than", "value_source": "literal", "literal_value": 0}
POSITIVE_AMOUNT = {"id": "positive_amount", "dataset_id": "lines", "field_id": "lines.line_amount", "operator": "greater_than", "value_source": "literal", "literal_value": 0}
TERMS = {"sold": {"filter_ids": ["sales_lines", "positive_quantity", "positive_amount"],
                  "meaning": "A line was sold when it is a charged sale: not a cancellation, quantity above zero and price above zero (stated as a line amount "
                             "above zero, which is the same once the quantity is above zero). Write-offs, stock corrections at price zero and bad-debt "
                             "adjustments are not sold. Cancellations are counted separately and not subtracted."}}
# Version 2026-12-12: the term "sold" also applies the certified `merchandise_lines` filter (the 26 non-goods stock codes that goods_sales leaves out),
# so bad-debt, fee, postage and manual adjustment lines (4,649 lines, GBP 862,413.55) no longer count as sold. Option (a) of
# docs/design/SOLD_TERM_ADJUSTMENTS.md, adopted by the owner on 2026-12-12 (program file `sold_term_option_a_v4`). Only the term changes: no filter,
# metric or dimension does, so units_sold and goods_sales keep their definitions. Versions 2026-11-28 to 2026-12-08 stay in the registry unchanged.
GOODS_SOLD_CERTIFIED = SERVICE / "semantic_registry_online_retail/contracts/online-retail-ii-v4.json"
GOODS_SOLD_VERSION = "2026-12-12"
GOODS_SOLD_TERMS = {"sold": {"filter_ids": ["sales_lines", "positive_quantity", "positive_amount", "merchandise_lines"],
                             "meaning": "A line was sold when it is a charged sale of goods: not a cancellation, quantity above zero, price above zero (stated as a "
                                        "line amount above zero, which is the same once the quantity is above zero), and its stock code is not one of the 26 "
                                        "non-goods codes (postage, manual adjustments, fees, bank charges, commission, discounts, samples, carriage, bad-debt "
                                        "adjustments, test rows and gift vouchers) that goods_sales also leaves out. Cancellations are counted separately and "
                                        "not subtracted."}}
TENANT = "retail"


def build(parquet: Path) -> SemanticRegistryDocument:
    """Needs the converted Online Retail II Parquet (the country list is profiled from it)."""
    draft = retail.document(3)
    doc, evidence = value_lists.with_known_values(draft, {retail.TABLE: Path(parquet)})
    raw = doc.model_dump(mode="json")
    raw["lifecycle"] = "certified"
    c = raw["contract"]
    c["tenant_id"], c["version"] = TENANT, VERSION
    c["metadata"] = {"certification": {
        "status": "certified for DuckDB on 2026-11-28 on the owner's recorded instruction (docs/execution/enterprise-analytics/agentic-data-stack-program.yaml, duckdb_complete_certifications)",
        "scope": "nine metrics and three dimensions over the invoice lines; no synonym is certified; 'revenue' is NOT defined",
        "scope_digest": hashlib.sha256(json.dumps({"m": [m["id"] for m in c["metrics"]], "d": [d["id"] for d in c["dimensions"]]}, separators=(",", ":")).encode()).hexdigest(),
        "non_merchandise_stock_codes": list(retail.NON_MERCHANDISE),
        "metric_notes": {m["id"]: m["description"] for m in retail.contract(3)["contract"]["metrics"] if m.get("description")},  # the metric model has no description field: the words live here
        "profiling_evidence": evidence,
        "evidence": "real data, 1,067,371 lines: goods sales and average invoice value equal independent numbers through the governed path (docs/evaluation/e2e-duckdb-summary.md)",
        "source": "Chen, D. (2012). Online Retail II. UCI Machine Learning Repository, https://doi.org/10.24432/C5CG6D. CC BY 4.0",
        "engine_note": "physical names are the local DuckDB table names; another engine needs a new version with its own names"}}
    return SemanticRegistryDocument.model_validate(raw)


def build_units() -> SemanticRegistryDocument:
    """Version 2026-12-02: the certified 2026-11-28 file with a unit on every metric, nothing else changed (so the profiling is not redone)."""
    raw = json.loads(CERTIFIED.read_text())
    c = raw["contract"]
    c["version"] = UNITS_VERSION
    for m in c["metrics"]:
        m["unit"] = UNITS[m["id"]]
    cert = c["metadata"]["certification"]
    cert["status"] += "; units added in version 2026-12-02 on the owner's approval (program file: retail_currency_gbp, retail_units_version)"
    cert["scope"] += "; every metric states its unit (GBP for the four money metrics, a counted thing for the rest)"
    return SemanticRegistryDocument.model_validate(raw)


def build_sold() -> SemanticRegistryDocument:
    """Version 2026-12-08: the certified 2026-12-02 file plus the certified word "sold" (two filters and one term), nothing else changed."""
    raw = json.loads(UNITS_CERTIFIED.read_text())
    c = raw["contract"]
    c["version"] = SOLD_VERSION
    c["filters"] += [dict(POSITIVE_QUANTITY), dict(POSITIVE_AMOUNT)]
    cert = c["metadata"]["certification"]
    cert["terms"] = json.loads(json.dumps(TERMS))
    cert["status"] += "; the word 'sold' certified in version 2026-12-08 on the owner's instruction (program file: retail_sold_definition)"
    cert["scope"] += "; one certified term, 'sold' (not a cancellation and quantity above zero); the units_sold metric keeps its own definition (sales lines)"
    return SemanticRegistryDocument.model_validate(raw)


def build_goods_sold() -> SemanticRegistryDocument:
    """Version 2026-12-12: the certified 2026-12-08 file with the term "sold" also applying the certified merchandise_lines filter, nothing else changed."""
    raw = json.loads(SOLD_CERTIFIED.read_text())
    c = raw["contract"]
    c["version"] = GOODS_SOLD_VERSION
    cert = c["metadata"]["certification"]
    cert["terms"] = json.loads(json.dumps(GOODS_SOLD_TERMS))
    cert["status"] += ("; the word 'sold' made goods only (it also applies the certified merchandise_lines filter) in version 2026-12-12 on the owner's "
                       "decision of 2026-12-12 (program file: sold_term_option_a_v4; docs/design/SOLD_TERM_ADJUSTMENTS.md, option a)")
    cert["scope"] = cert["scope"].replace("one certified term, 'sold' (not a cancellation and quantity above zero)",
                                          "one certified term, 'sold' (not a cancellation, quantity and price above zero, goods only)")
    return SemanticRegistryDocument.model_validate(raw)


def render(parquet: Path) -> str:
    return json.dumps(build(parquet).model_dump(mode="json"), indent=2, sort_keys=True) + "\n"


if __name__ == "__main__":
    import sys

    CERTIFIED.parent.mkdir(parents=True, exist_ok=True)
    CERTIFIED.write_text(render(Path(sys.argv[1])))
    UNITS_CERTIFIED.write_text(json.dumps(build_units().model_dump(mode="json"), indent=2, sort_keys=True) + "\n")
    SOLD_CERTIFIED.write_text(json.dumps(build_sold().model_dump(mode="json"), indent=2, sort_keys=True) + "\n")
    GOODS_SOLD_CERTIFIED.write_text(json.dumps(build_goods_sold().model_dump(mode="json"), indent=2, sort_keys=True) + "\n")
