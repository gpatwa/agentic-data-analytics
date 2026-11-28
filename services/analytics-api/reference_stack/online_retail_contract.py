"""The certified `online-retail-ii` contract, for DuckDB: fixture-3 (goods sales, average invoice value, sales invoices, the product dimension, customer_id restricted) with a profiled
country list, certified on the owner's recorded instruction.

The owner asked for the domain-expert recommendations to be done and said "complete 5" (certify, on DuckDB only) on 2026-11-28 (program file `duckdb_complete_certifications`).
Decisions taken, each a recommendation of the domain-expert review: total sales stays inclusive (it reconciles to invoices); a separate `goods_sales` leaves out the reviewed list of
non-goods stock codes in `NON_MERCHANDISE`; "revenue" is NOT certified (no synonym, no definition) because its meaning is undecided; `average_invoice_value` is certified and says that
postage lines are included; `customer_id` is restricted and the compiler refuses it as a filter or a grouping. Source: Chen, D. (2012). Online Retail II, UCI Machine Learning Repository,
https://doi.org/10.24432/C5CG6D (CC BY 4.0). Currency is not stated by the source and is not asserted."""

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


def render(parquet: Path) -> str:
    return json.dumps(build(parquet).model_dump(mode="json"), indent=2, sort_keys=True) + "\n"


if __name__ == "__main__":
    import sys

    CERTIFIED.parent.mkdir(parents=True, exist_ok=True)
    CERTIFIED.write_text(render(Path(sys.argv[1])))
