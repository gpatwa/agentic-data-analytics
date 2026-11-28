"""The certified `food-delivery-orders-clean` contract, for DuckDB: the draft over `orders_clean`, with profiled value lists, certified on the owner's recorded instruction.

The owner asked for the domain-expert recommendations to be done and said "complete 5" (certify, on DuckDB only) on 2026-11-28 (program file `duckdb_complete_certifications`).
What it holds: the nine drafted metrics and seven dimensions that answered all 17 answerable builder questions correctly on the generated data. What backs it: the profiling evidence
below (distinct values and the reason a list was or was not made), the answer-key run (`docs/evaluation/e2e-duckdb-synthetic-report.md`) and the dry-run review. No synonym is certified.
The meaning lives in the view `orders_clean` (cuisine from `restaurants`, the order time in each city's local time, on top of `orders_current`): the view and this contract are
versioned together. Physical names are the local DuckDB table names; another engine needs its own version."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from packages.platform_contracts.semantic import SemanticRegistryDocument
from reference_stack import e2e_synthetic as syn
from reference_stack import value_lists

SERVICE = Path(__file__).resolve().parent.parent
CERTIFIED = SERVICE / "semantic_registry_synthetic_clean/contracts/food-delivery-orders-clean-v1.json"
VERSION = "2026-11-28"
TENANT = "synthetic"


def _source(parquet_dir: Path, data_dir: Path) -> tuple[SemanticRegistryDocument, dict[str, Path]]:
    sources = syn.prepare(data_dir, parquet_dir)
    return SemanticRegistryDocument.model_validate(syn.contract(sources[syn.CLEAN_VIEW])), {syn.CLEAN_VIEW: sources[syn.CLEAN_VIEW]}


def scope_digest(doc: SemanticRegistryDocument) -> str:
    c = doc.contract
    return hashlib.sha256(json.dumps({"m": [m.id for m in c.metrics], "d": [d.id for d in c.dimensions]}, separators=(",", ":")).encode()).hexdigest()


def build(data_dir: Path, work_dir: Path) -> SemanticRegistryDocument:
    """Needs the generated tier S data (the profile of its values is part of what is certified)."""
    draft, sources = _source(Path(work_dir), Path(data_dir))
    notes = {m["id"]: m["description"] for m in syn.contract(sources[syn.CLEAN_VIEW])["contract"]["metrics"] if m.get("description")}
    doc, evidence = value_lists.with_known_values(draft, sources)
    raw = doc.model_dump(mode="json")
    raw["lifecycle"] = "certified"
    c = raw["contract"]
    c["tenant_id"], c["version"] = TENANT, VERSION
    c["metadata"] = {"certification": {
        "status": "certified for DuckDB on 2026-11-28 on the owner's recorded instruction (docs/execution/enterprise-analytics/agentic-data-stack-program.yaml, duckdb_complete_certifications)",
        "scope": "nine metrics and seven dimensions over the view orders_clean; no synonym is certified; refunds, net value and reversal rows are NOT covered (they are refused)",
        "scope_digest": scope_digest(doc),
        "profiling_evidence": evidence,
        "metric_notes": notes,  # the metric model has no description field: the words live here
        "evidence": "the 30 builder questions on the generated tier S data: 17 of 17 answerable correct, no wrong number (docs/evaluation/e2e-duckdb-synthetic-report.md); the dry-run review (docs/design/ORDERS_CLEAN_DRYRUN_REVIEW.md)",
        "engine_note": "physical names are the local DuckDB table names; another engine needs a new version with its own names",
        "view_note": "the meaning lives in the view orders_clean (on orders_current and restaurants); if the view changes, this meaning changes: version them together",
        "drafted_by": "an authored draft, validated by the product's validator; the product's own model was not called"}}
    return SemanticRegistryDocument.model_validate(raw)


def render(data_dir: Path, work_dir: Path) -> str:
    return json.dumps(build(data_dir, work_dir).model_dump(mode="json"), indent=2, sort_keys=True) + "\n"


if __name__ == "__main__":
    import sys

    data, work = Path(sys.argv[1]), Path(sys.argv[2])
    CERTIFIED.parent.mkdir(parents=True, exist_ok=True)
    CERTIFIED.write_text(render(data, work))
