"""An intent without `analysis` compiles byte-for-byte as it did before analysis operators existed (WP-E3 to WP-E5).

`data/compiled_before_analysis.json` was written by `record()` below from the compiler on main (commit 1e938ec), before any operator was
added. It holds a digest of the SQL, parameters, filters and joins (or the refusal code) for every recorded retail and synthetic question that has a
contract in the repository, and for every metric of those contracts alone and by every dimension, on two dialects. Regenerate it only when a
change to ordinary compilation is intended: `PYTHONPATH=.:../.. python3 tests/test_compiler_unchanged_without_analysis.py`.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from reference_stack import e2e_online_retail as retail
from reference_stack import synthetic_star_contract as star

from app.compiler import CompilationError
from app.compiler.adapter import DuckDBCompilerAdapter, PostgreSQLCompilerAdapter
from packages.platform_contracts.analytics_intent import AnalyticalIntent
from packages.platform_contracts.semantic import SemanticContract, SemanticRegistryDocument

SERVICE = Path(__file__).resolve().parent.parent
GOLDEN = Path(__file__).resolve().parent / "data" / "compiled_before_analysis.json"


def contracts() -> dict[str, SemanticContract]:
    out = {}
    for path in sorted(SERVICE.glob("semantic_registry_online_retail/contracts/*.json")) + sorted(SERVICE.glob("semantic_registry_synthetic*/contracts/*.json")):
        c = SemanticRegistryDocument.model_validate(json.loads(path.read_text())).contract
        out[f"{c.id}@{c.version}"] = c
    for version in (1, 2, 3):
        c = retail.document(version).contract
        out[f"{c.id}@{c.version}"] = c
    draft = star.build().contract
    out["star@v1"] = draft
    raw = draft.model_dump(mode="json")
    raw["contract_version"] = "v2"  # the same draft with joins switched on, to cover the multi-table compiler
    out["star@v2"] = SemanticContract.model_validate(raw)
    return out


def questions(name: str, c: SemanticContract) -> dict[str, dict]:
    ref = {"contract_id": c.id, "contract_version": c.version}
    out = {}
    for path in sorted(SERVICE.glob("reference_stack/e2e_recorded/*replies.json")):
        for case, reply in json.loads(path.read_text()).items():
            if isinstance(reply, dict) and reply.get("semantic_contract") == ref and not name.startswith("star"):
                out[f"{path.stem}/{case}"] = reply
    for metric in c.metrics:
        base = {"query_id": "q", "tenant_id": c.tenant_id, "dataset_id": metric.dataset_id, "semantic_contract": ref, "metrics": [{"metric_id": metric.id}]}
        out[metric.id] = base
        for d in c.dimensions:
            group = {"dimension_id": d.id, **({"time_granularity": "month"} if d.dimension_type == "temporal" else {})}
            out[f"{metric.id} by {d.id}"] = {**base, "group_by": [group], "sort": [{"target_kind": "metric", "target_id": metric.id, "direction": "desc"}], "limit": 10}
    return out


def record() -> dict[str, str]:
    out = {}
    for name, c in sorted(contracts().items()):
        values = {f.id: "x" for f in c.filters}
        for label, raw in questions(name, c).items():
            for compiler in (DuckDBCompilerAdapter(), PostgreSQLCompilerAdapter()):
                try:
                    plan = compiler.compile(AnalyticalIntent.model_validate(raw), c, values)
                    material = repr((plan.sql, sorted(plan.parameters.items()), plan.applied_filter_ids, plan.applied_join_ids, plan.dialect))
                    result = hashlib.sha256(material.encode()).hexdigest()[:20]
                except (CompilationError, ValueError) as exc:
                    result = f"refused:{getattr(exc, 'code', type(exc).__name__)}"
                out[f"{name} | {label} | {compiler.dialect}"] = result
    return out


def test_every_existing_retail_and_synthetic_question_compiles_byte_for_byte_as_before():
    before = json.loads(GOLDEN.read_text())
    now = record()
    changed = {key: (before[key], now.get(key)) for key in before if now.get(key) != before[key]}
    assert not changed, f"{len(changed)} of {len(before)} compilations changed, for example {list(changed.items())[:3]}"
    assert len(before) > 500 and sum(not v.startswith("refused") for v in before.values()) > 300


if __name__ == "__main__":
    GOLDEN.parent.mkdir(exist_ok=True)
    GOLDEN.write_text(json.dumps(record(), indent=0, sort_keys=True) + "\n")
