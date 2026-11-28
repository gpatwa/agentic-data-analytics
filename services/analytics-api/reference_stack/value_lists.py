"""Profile the values of low-cardinality text dimensions and put them in the contract, with the evidence a certifier needs.

For every non-restricted text field that a categorical dimension reads, count its distinct values (over the data the contract is certified against). Up to
`MAX_KNOWN_VALUES` (50) distinct values become the field's `known_values`; more than that, or two spellings that differ only by case or whitespace (`Pizza`, `pizza`),
means no list and a stated reason: the second is the signal that the data needs cleaning first (the contract validator refuses such a list on purpose).

What the list does at run time: the model is shown the exact stored spelling; a requested value is matched after case and whitespace are normalised (never fuzzily);
a value that is not in the list is refused as "not found" instead of being answered with a zero."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import duckdb

from packages.platform_contracts.semantic import MAX_KNOWN_VALUES, SemanticRegistryDocument
from packages.platform_contracts.semantic_terms import normalize_value


def profile(document: SemanticRegistryDocument, sources: dict[str, Path]) -> tuple[dict[str, list[str]], dict[str, dict[str, Any]]]:
    """(field id -> known values, field id -> evidence) for every field a categorical dimension reads."""
    contract = document.contract
    datasets = {d.id: d for d in contract.datasets}
    fields = {f.id: f for f in contract.fields}
    con = duckdb.connect()
    lists: dict[str, list[str]] = {}
    evidence: dict[str, dict[str, Any]] = {}
    for dim in contract.dimensions:
        field = fields[dim.field_id]
        if dim.dimension_type != "categorical" or field.data_type != "string" or field.id in evidence:
            continue
        if field.classification == "restricted":
            evidence[field.id] = {"listed": False, "reason": "restricted field: never listed"}
            continue
        path = sources[datasets[field.dataset_id].physical_name]
        rows = con.execute(f"SELECT {field.physical_name} AS v, COUNT(*) AS n FROM read_parquet('{path.as_posix()}') WHERE {field.physical_name} IS NOT NULL GROUP BY 1").fetchall()
        distinct = len(rows)
        collisions: dict[str, list[str]] = {}
        for value, _ in rows:
            collisions.setdefault(normalize_value(value), []).append(value)
        collisions = {k: v for k, v in collisions.items() if len(v) > 1}
        if collisions:
            evidence[field.id] = {"distinct": distinct, "listed": False, "reason": "spellings that differ only by case or whitespace: the data needs cleaning first",
                                  "examples": sorted(next(iter(collisions.values())))[:4]}
        elif distinct > MAX_KNOWN_VALUES:
            evidence[field.id] = {"distinct": distinct, "listed": False, "reason": f"more than {MAX_KNOWN_VALUES} distinct values"}
        else:
            lists[field.id] = sorted(v for v, _ in rows)
            evidence[field.id] = {"distinct": distinct, "listed": True, "reason": "profiled"}
    return lists, evidence


def with_known_values(document: SemanticRegistryDocument, sources: dict[str, Path]) -> tuple[SemanticRegistryDocument, dict[str, dict[str, Any]]]:
    lists, evidence = profile(document, sources)
    raw = document.model_dump(mode="json")
    for field in raw["contract"]["fields"]:
        if field["id"] in lists:
            field["known_values"] = lists[field["id"]]
    return SemanticRegistryDocument.model_validate(raw), evidence
