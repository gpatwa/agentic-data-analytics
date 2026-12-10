"""Profile each join's keys in the data and say whether the data supports the cardinality the contract declares.

For each join: rows and distinct keys on both sides, `from` rows with a null key, and `from` rows whose key is missing from the `to` side (orphans).
The result is the join's `evidence` (contract format v2). It is evidence for a certifier and certifies nothing.

`certifiable(join, evidence)` is False when a side declared "one" holds a key twice: joining to it would repeat rows and inflate totals. Orphans and null
keys do not block, because a left join keeps those rows; a certifier should still read them before choosing an inner join, which drops them. A join with
`history` repeats keys on its `to` side on purpose, so it is judged by its validity ranges instead: `overlapping_versions` counts the pairs of rows of one
key whose ranges (valid_from up to but not including valid_to) overlap, and it must be zero.
"""

from __future__ import annotations

from pathlib import Path

import duckdb

from packages.platform_contracts.semantic import SemanticContract, SemanticJoin, SemanticJoinEvidence


def certifiable(join: SemanticJoin, evidence: SemanticJoinEvidence | None) -> bool:
    """True only with evidence that every side the join declares "one" holds each key once. No evidence is not certifiable."""
    return evidence is not None and not join.evidence_problems(evidence)


def profile(contract: SemanticContract, sources: dict[str, Path]) -> dict[str, SemanticJoinEvidence]:
    """join id -> evidence, for every join in the contract. `sources` maps a dataset's physical name to its Parquet file."""
    datasets = {d.id: d for d in contract.datasets}
    columns = {f.id: _quote(f.physical_name) for f in contract.fields}
    con = duckdb.connect()
    try:
        out = {}
        for join in contract.joins:
            sides = []
            for dataset_id, field_ids in ((join.from_dataset_id, join.from_field_ids), (join.to_dataset_id, join.to_field_ids)):
                path = str(sources[datasets[dataset_id].physical_name]).replace("'", "''")
                keys = ", ".join(f"{columns[i]} AS k{n}" for n, i in enumerate(field_ids))
                sides.append(f"(SELECT {keys} FROM read_parquet('{path}'))")
            width = range(len(join.from_field_ids))
            present = " AND ".join(f"k{n} IS NOT NULL" for n in width)
            match = " AND ".join(f"t.k{n} = f.k{n}" for n in width)
            counts = []
            for side in sides:
                rows, keyed = con.execute(f"SELECT COUNT(*), COUNT(*) FILTER (WHERE {present}) FROM {side}").fetchone()
                (distinct,) = con.execute(f"SELECT COUNT(*) FROM (SELECT DISTINCT * FROM {side} WHERE {present})").fetchone()
                counts.append((rows, rows - keyed, distinct))
            (orphans,) = con.execute(
                f"SELECT COUNT(*) FROM (SELECT * FROM {sides[0]} WHERE {present}) f WHERE NOT EXISTS (SELECT 1 FROM {sides[1]} t WHERE {match})"
            ).fetchone()
            (from_rows, from_null, from_distinct), (to_rows, to_null, to_distinct) = counts
            overlaps = None
            if join.history:
                path = str(sources[datasets[join.to_dataset_id].physical_name]).replace("'", "''")
                keys = ", ".join(f"{columns[i]} AS k{n}" for n, i in enumerate(join.to_field_ids))
                bounds = f"{columns[join.history.valid_from_field_id]} AS lo, {columns[join.history.valid_to_field_id]} AS hi"
                con.execute(f"CREATE OR REPLACE TEMP TABLE versions AS SELECT row_number() OVER () AS n, {keys}, {bounds} FROM read_parquet('{path}')")
                same = " AND ".join(f"a.k{n} = b.k{n}" for n in width)
                (overlaps,) = con.execute(f"SELECT COUNT(*) FROM versions a JOIN versions b ON {same} AND a.n < b.n AND a.lo < b.hi AND b.lo < a.hi").fetchone()
            out[join.id] = SemanticJoinEvidence(from_rows=from_rows, from_distinct_keys=from_distinct, null_key_rows=from_null, orphan_rows=orphans,
                                                to_rows=to_rows, to_distinct_keys=to_distinct, to_null_key_rows=to_null, overlapping_versions=overlaps)
        return out
    finally:
        con.close()


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'
