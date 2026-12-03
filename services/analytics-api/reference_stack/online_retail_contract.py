"""The certified `online-retail-ii` contract, for DuckDB: fixture-3 (goods sales, average invoice value, sales invoices, the product dimension, customer_id restricted) with a profiled
country list, certified on the owner's recorded instruction.

The owner asked for the domain-expert recommendations to be done and said "complete 5" (certify, on DuckDB only) on 2026-11-28 (program file `duckdb_complete_certifications`).
Decisions taken, each a recommendation of the domain-expert review: total sales stays inclusive (it reconciles to invoices); a separate `goods_sales` leaves out the reviewed list of
non-goods stock codes in `NON_MERCHANDISE`; "revenue" is NOT certified (no synonym, no definition) because its meaning is undecided; `average_invoice_value` is certified and says that
postage lines are included; `customer_id` is restricted and the compiler refuses it as a filter or a grouping. Source: Chen, D. (2012). Online Retail II, UCI Machine Learning Repository,
https://doi.org/10.24432/C5CG6D (CC BY 4.0). Version 2026-11-28 states no currency; version 2026-12-02 states GBP on the owner's acceptance of the source's own sentence."""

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


def render(parquet: Path) -> str:
    return json.dumps(build(parquet).model_dump(mode="json"), indent=2, sort_keys=True) + "\n"


if __name__ == "__main__":
    import sys

    CERTIFIED.parent.mkdir(parents=True, exist_ok=True)
    CERTIFIED.write_text(render(Path(sys.argv[1])))
    UNITS_CERTIFIED.write_text(json.dumps(build_units().model_dump(mode="json"), indent=2, sort_keys=True) + "\n")
