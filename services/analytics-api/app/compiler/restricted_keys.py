"""Restricted ids as hidden partition keys (WP-G2, policy P1).

The owner approved policy `restricted_ids_as_partition_keys` (program file, 2026-12-09): a restricted identifier such as a customer id may be used
only to group or count inside a certified analysis operator, is never shown in a result, a prompt or evidence, and every result group must cover at
least 10 distinct people. It changes no field's classification, and the standard path still cannot name a restricted column.

Where a restricted key may be used, and nowhere else:

* the entity of a certified `per_entity` metric (orders per customer, averaged);
* the entity of `consecutive_periods`, which then returns how many people had a run, never who;
* the entity of `cohort_retention`.

Grouping by, filtering on or selecting a restricted field stays refused (`restricted_field`), as does an operator over a per-person metric.

The minimum group size: the compiler adds `COUNT(DISTINCT <key>) AS ada_people` to every output group, and the executor (`suppress_small_groups`)
drops each row whose count is under `MIN_PEOPLE_PER_GROUP`, then drops the column itself, before anything else sees the result. The count is never
shown; the answer says how many groups were left out and why ("fewer than 10 people").

Which people the hidden count holds is the compiler's choice, made so the count covers the people the shown number describes (owner's decision
`streak_floor_reading_b`, 2026-12-12): for a streak count, the people with a run (a 0 counts the whole group, so it is shown only when the group has
at least 10); for a retention share, the people still retained in that cell. This step stays the only place rows are dropped.
"""

from __future__ import annotations

import dataclasses
from typing import Any

from packages.platform_contracts.semantic import SemanticContract

POLICY_ENTRY = "restricted_ids_as_partition_keys"  # the approval in docs/execution/enterprise-analytics/agentic-data-stack-program.yaml
MIN_PEOPLE_PER_GROUP = 10  # that approval's threshold; changing it is the owner's decision
PEOPLE_COLUMN = "ada_people"  # reserved: the compiler's own names start with ada_, so no certified name can collide with it
SUPPRESSED_REASON = f"fewer than {MIN_PEOPLE_PER_GROUP} people"
PARTITION_KEY_OPERATORS = ("consecutive_periods", "cohort_retention")


def restricted_field_ids(contract: SemanticContract) -> set[str]:
    return {f.id for f in contract.fields if f.classification == "restricted"}


def is_restricted_dimension(contract: SemanticContract, dimension_id: str | None) -> bool:
    if not dimension_id:
        return False
    dimension = next((d for d in contract.dimensions if d.id == dimension_id), None)
    return dimension is not None and dimension.field_id in restricted_field_ids(contract)


def people_count(key: str) -> str:
    """The hidden count the compiler adds for a group built over the restricted key expression `key`."""
    return f"COUNT(DISTINCT {key}) AS {PEOPLE_COLUMN}"


def suppress_small_groups(result: Any) -> Any:
    """The executor's step for a result with the hidden people count: rows under the minimum are dropped, then the column. A result without the
    column is returned unchanged. The number of groups left out is kept on the result (`suppressed_groups`) for the answer's stated reason."""
    columns = tuple(result.columns)
    if PEOPLE_COLUMN not in columns:
        return result
    at = columns.index(PEOPLE_COLUMN)
    kept, dropped = [], 0
    for row in result.rows:
        people = row[at]
        if people is None or int(people) < MIN_PEOPLE_PER_GROUP:
            dropped += 1
            continue
        kept.append(tuple(value for i, value in enumerate(row) if i != at))
    return dataclasses.replace(result, columns=tuple(c for c in columns if c != PEOPLE_COLUMN), rows=tuple(kept), suppressed_groups=dropped)
