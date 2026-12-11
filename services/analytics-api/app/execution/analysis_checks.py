"""Result checks for the analysis operators (WP-E6).

An analysis answer is a window or a comparison over the ordinary grouped result (`app/compiler/analysis.py`). The plain checks in
`result_validation` reconcile a metric-by-grouping result against a control total; an operator's own column (a rank, a share, a running total,
a change) needs a check of its own. Each check here is plain Python over the returned rows, independent of the SQL that produced them: it recomputes
or bounds the operator's column from the other columns of the same result. A failed check blocks the answer like any other result check.

Some invariants need every group of the result. When the result stops at the intent's row limit, only the checks that hold for part of a result
run, and a warning says the rest were skipped. What no check here can see from the result alone is written in `OPERATOR_CHECKS`, so nobody reads
more into a passed check than it shows.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Callable, Sequence
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from app.compiler.restricted_keys import (
    is_restricted_dimension,  # the compiler's own rule, so the check and the compiler never disagree
)
from packages.platform_contracts.analytics_intent import AnalyticalIntent
from packages.platform_contracts.semantic import SemanticContract

Report = Callable[[str, str], None]

# What each operator's check establishes, and what it cannot. Shown in evidence and docs; never row values.
OPERATOR_CHECKS: dict[str, str] = {
    "having": "every returned group passes the threshold. Not checkable from the result alone: that no group which passes is missing.",
    "rank": "each rank is one plus the number of groups with a strictly better value in its partition (ties share a rank). With a partial "
            "result: a better value never has a worse rank.",
    "top_n_within": "every rank is between 1 and N, and is one plus the number of strictly better groups returned in its partition, so a "
                    "partition holds more than N groups only through a tie at the cut. Not checkable from the result alone: that a group "
                    "left out was really below the cut.",
    "share_of_total": "each share is its value divided by its partition's total, the shares of a partition add up to 1, and a partition "
                      "totalling zero has no shares. With a partial result: value divided by share is the same within a partition.",
    "running_total": "each running total is the sum of its partition's values up to and including its period, so the last one equals the "
                     "partition's total (and the totals never fall when the values are not negative).",
    "change_vs_previous": "the difference is the value minus the previous one, the percent change is the difference over the previous value "
                          "(none when that is zero), and the previous value is the previous period's value under the metric's certified "
                          "change rule.",
    "compare_snapshots": "the difference is the second value minus the first, and the status (added, removed, changed, unchanged) agrees with "
                         "the two values. Not checkable from the result alone: that each value is the metric in its period.",
    "consecutive_periods": "each run is at least the minimum length, its length is the number of periods from its first to its last, and two "
                           "runs of the same entity are separated by at least one missing period. Not checkable from the result alone: that "
                           "every period inside a run had a row.",
    "consecutive_periods:people": "each count of people with a run is a whole number, not negative. Not checkable from the result alone: the "
                                  "counts themselves, since the people are not in the result.",
    "cohort_retention": "each offset is a whole number of periods, not negative; each share is above 0 and at most 1; every cohort has its "
                        "own period (offset 0) at a share of exactly 1; and each (cohort, offset) appears once. Not checkable from the result "
                        "alone: the shares of later periods, since the people are not in the result.",
    "state_transition": "each count is a positive whole number, each (from, to) pair appears once, and each new state is one the certified "
                        "mapping allows for its old state. Not checkable from the result alone: the counts themselves.",
}
WEIGHTED_PERCENTILE_CHECK = ("a weighted percentile is checked to be a finite number. Not checkable from the result alone: that it lies "
                             "between the smallest and largest value of its measure, which the result does not hold.")

_ABS_TOLERANCE = Decimal("1e-9")
_REL_TOLERANCE = Decimal("1e-9")
_SHARE_SUM_TOLERANCE = Decimal("1e-6")
_STATUSES = {"added", "removed", "changed", "unchanged"}
_NEEDS_EVERY_GROUP = ("rank", "top_n_within", "share_of_total", "running_total", "change_vs_previous")


def check_name(intent: AnalyticalIntent, contract: SemanticContract) -> str:
    """The key of the operator's check in `OPERATOR_CHECKS`: an operator over a hidden restricted entity has a check of its own."""
    operator = intent.analysis.operator
    return f"{operator}:people" if operator == "consecutive_periods" and _hidden_entity(intent, contract) else operator


def _hidden_entity(intent: AnalyticalIntent, contract: SemanticContract) -> bool:
    return is_restricted_dimension(contract, intent.analysis.entity_dimension_id)


def _outer(intent: AnalyticalIntent) -> list[str]:
    """The groupings apart from the operator's period and entity, as result columns."""
    a = intent.analysis
    return [f"dimension_{i}" for i, g in enumerate(intent.group_by) if g.dimension_id not in (a.order_dimension_id, a.entity_dimension_id)]


def analysis_columns(intent: AnalyticalIntent, contract: SemanticContract) -> tuple[str, ...]:
    """The columns the compiler returns for the intent's operator, in order."""
    analysis = intent.analysis
    dims = [f"dimension_{i}" for i in range(len(intent.group_by))]
    base = [*dims, *(f"metric_{i}" for i in range(len(intent.metrics)))]
    operator = analysis.operator
    if operator == "having":
        return tuple(base)
    if operator in ("rank", "top_n_within", "share_of_total", "running_total"):
        return (*base, "analysis_0")
    if operator == "change_vs_previous":
        extra = ["analysis_0", "analysis_1", "analysis_2"]
        rule = _metric(contract, analysis.metric_id).change_rule
        if rule is not None and rule.on_zero == "not_applicable":
            extra.append("analysis_3")
        return (*base, *extra)
    if operator == "compare_snapshots":
        return (*_others(intent, analysis.order_dimension_id), "analysis_0", "analysis_1", "analysis_2", "analysis_3")
    if operator == "consecutive_periods":
        if _hidden_entity(intent, contract):
            return (*_outer(intent), "analysis_0")
        return (*_others(intent, analysis.order_dimension_id), "analysis_0", "analysis_1", "analysis_2")
    if operator == "cohort_retention":
        return (*_outer(intent), "analysis_0", "analysis_1", "analysis_2")
    if operator == "state_transition":
        return ("analysis_0", "analysis_1", "analysis_2")
    raise ValueError(f"no result check for operator {operator}")


def key_columns(intent: AnalyticalIntent, contract: SemanticContract | None = None) -> tuple[str, ...]:
    """The columns that name one row of the operator's result: no two rows may share them."""
    analysis = intent.analysis
    if analysis.operator == "cohort_retention":
        return (*_outer(intent), "analysis_0", "analysis_1")
    if analysis.operator == "consecutive_periods" and contract is not None and _hidden_entity(intent, contract):
        return tuple(_outer(intent))
    if analysis.operator in ("compare_snapshots",):
        return tuple(_others(intent, analysis.order_dimension_id))
    if analysis.operator == "consecutive_periods":
        return (*_others(intent, analysis.order_dimension_id), "analysis_0")
    if analysis.operator == "state_transition":
        return ("analysis_0", "analysis_1")
    return tuple(f"dimension_{i}" for i in range(len(intent.group_by)))


def reconciles_with_control(intent: AnalyticalIntent) -> bool:
    """Whether the result holds every group of the ordinary query, with its metric columns unchanged, so the plain control-total reconciliation
    still applies. `having` and `top_n_within` keep some groups; `change_vs_previous` leaves out the groups with no period; the others reshape."""
    return intent.analysis.operator in ("rank", "share_of_total", "running_total")


def check_analysis(columns: Sequence[str], rows: Sequence[Sequence[Any]], intent: AnalyticalIntent, contract: SemanticContract, *,
                   complete: bool, block: Report, warn: Report) -> str:
    """Run the operator's check. Returns the check's name for the report."""
    operator = intent.analysis.operator
    table = [dict(zip(columns, row, strict=True)) for row in rows]
    if not complete and operator in _NEEDS_EVERY_GROUP:
        warn("analysis_check_partial", f"the result stops at the row limit, so only the {operator} checks that hold for part of a result ran")
    name = check_name(intent, contract)
    _CHECKS[name](table, intent, contract, complete, block)
    return f"analysis:{name}"


# ---- operators --------------------------------------------------------------------------------------------------------------------------------


def _having(rows, intent, contract, complete, block) -> None:
    a = intent.analysis
    metric = _metric_column(intent, a.metric_id)
    threshold = _num(a.value)
    for row in rows:
        value = _num(row[metric])
        if value is None or not _compare(value, a.comparison, threshold):
            block("analysis_having_violated", f"a returned group does not satisfy {a.metric_id} {a.comparison.replace('_', ' ')} the threshold")
            return


def _rank(rows, intent, contract, complete, block) -> None:
    _check_ranks(rows, intent, complete, block, code="analysis_rank_wrong")


def _top_n_within(rows, intent, contract, complete, block) -> None:
    a = intent.analysis
    metric = _metric_column(intent, a.metric_id)
    for row in rows:
        rank = row["analysis_0"]
        if _num(row[metric]) is None:
            block("analysis_top_n_wrong", "a group with no value is in a top-N result")
            return
        if not _whole(rank) or not 1 <= int(rank) <= a.n:
            block("analysis_top_n_wrong", f"a returned rank is outside 1 to {a.n}")
            return
    # Every group better than a kept one is also kept (its rank is smaller), so among the returned rows the rank can be recomputed exactly.
    _check_ranks(rows, intent, complete, block, code="analysis_top_n_wrong")


def _share_of_total(rows, intent, contract, complete, block) -> None:
    a = intent.analysis
    metric = _metric_column(intent, a.metric_id)
    for partition in _partitions(rows, _partition_columns(intent, a.partition_dimension_id)).values():
        values = [_num(r[metric]) for r in partition]
        shares = [_num(r["analysis_0"]) for r in partition]
        if any(s is not None and not s.is_finite() for s in shares):
            block("analysis_share_wrong", "a share is not a finite number")
            return
        if complete:
            total = sum((v for v in values if v is not None), Decimal(0))
            if total == 0:
                if any(s is not None for s in shares):
                    block("analysis_share_wrong", "a partition that totals zero has a share")
                    return
                continue
            for value, share in zip(values, shares, strict=True):
                expected = None if value is None else value / total
                if not _same(share, expected):
                    block("analysis_share_wrong", "a share is not its value divided by its partition's total")
                    return
            given = sum((s for s in shares if s is not None), Decimal(0))
            if abs(given - 1) > _SHARE_SUM_TOLERANCE:
                block("analysis_share_sum_wrong", "the shares of a partition do not add up to 1")
                return
        else:
            if any(v is None and s is not None for v, s in zip(values, shares, strict=True)):
                block("analysis_share_wrong", "a group with no value has a share")
                return
            ratios = [v / s for v, s in zip(values, shares, strict=True) if v is not None and s not in (None, 0)]
            if any(not _same(r, ratios[0]) for r in ratios[1:]):
                block("analysis_share_wrong", "the shares of a partition are not in proportion to its values")
                return


def _running_total(rows, intent, contract, complete, block) -> None:
    if not complete:
        return  # a running total needs every earlier period of its partition; nothing holds for a slice
    a = intent.analysis
    metric = _metric_column(intent, a.metric_id)
    along = _dimension_column(intent, a.order_dimension_id)
    for partition in _partitions(rows, [c for c in _dimension_columns(intent) if c != along]).values():
        running: Decimal | None = None
        for row in sorted(partition, key=lambda r: _order_key(r[along])):
            value = _num(row[metric])
            if value is not None:
                running = value if running is None else running + value
            if not _same(_num(row["analysis_0"]), running):
                block("analysis_running_total_wrong", "a running total is not the sum of its partition's values up to its period")
                return


def _change_vs_previous(rows, intent, contract, complete, block) -> None:
    a = intent.analysis
    metric = _metric_column(intent, a.metric_id)
    period = _dimension_column(intent, a.order_dimension_id)
    rule = _metric(contract, a.metric_id).change_rule
    grain = _grain(intent, a.order_dimension_id)
    for row in rows:
        value, previous, difference, percent = (_num(row[c]) for c in (metric, "analysis_0", "analysis_1", "analysis_2"))
        if row[period] is None:
            block("analysis_change_wrong", "a row with no period is in a change against the previous period")
            return
        expected_difference = value - previous if value is not None and previous is not None else None
        if not _same(difference, expected_difference):
            block("analysis_change_wrong", "a difference is not the value minus the previous value")
            return
        expected_percent = expected_difference / previous if expected_difference is not None and previous != 0 else None
        if not _same(percent, expected_percent):
            block("analysis_change_wrong", "a percent change is not the difference over the previous value")
            return
        if "analysis_3" in row and (row["analysis_3"] == "n/a") != (previous == 0):
            block("analysis_change_wrong", "n/a is not given exactly when the previous value is zero")
            return
    if not complete:
        return
    for partition in _partitions(rows, [c for c in _dimension_columns(intent) if c != period]).values():
        ordered = sorted(partition, key=lambda r: _order_key(r[period]))
        for before, row in zip([None, *ordered], ordered, strict=False):
            expected = None
            if before is not None and (rule.previous == "recorded_period" or _step(before[period], grain, 1) == row[period]):
                expected = _num(before[metric])
            if not _same(_num(row["analysis_0"]), expected):
                block("analysis_change_previous_wrong", "a previous value is not the previous period's value under the certified change rule")
                return


def _compare_snapshots(rows, intent, contract, complete, block) -> None:
    for row in rows:
        first, second, difference, status = _num(row["analysis_0"]), _num(row["analysis_1"]), _num(row["analysis_2"]), row["analysis_3"]
        if status not in _STATUSES:
            block("analysis_snapshot_wrong", "a comparison row has no known status")
            return
        if not _same(difference, second - first if first is not None and second is not None else None):
            block("analysis_snapshot_wrong", "a difference is not the second value minus the first")
            return
        agrees = {
            "added": first is None,
            "removed": second is None,
            "unchanged": _same(first, second),
            "changed": not _same(first, second),
        }[status]
        if not agrees:
            block("analysis_snapshot_wrong", f"a row marked {status} does not match its two values")
            return


def _consecutive_periods(rows, intent, contract, complete, block) -> None:
    a = intent.analysis
    grain = _grain(intent, a.order_dimension_id)
    keys = _others(intent, a.order_dimension_id)
    for row in rows:
        start, end, length = row["analysis_0"], row["analysis_1"], row["analysis_2"]
        if start is None or end is None or not _whole(length) or int(length) < a.min_run or end < start:
            block("analysis_run_wrong", f"a run is empty, reversed or shorter than {a.min_run} periods")
            return
        if _step(start, grain, int(length) - 1) != end:
            block("analysis_run_wrong", "a run's length is not the number of periods from its first to its last")
            return
    for runs in _partitions(rows, keys).values():
        ordered = sorted(runs, key=lambda r: r["analysis_0"])
        for earlier, later in zip(ordered, ordered[1:], strict=False):
            if later["analysis_0"] <= _step(earlier["analysis_1"], grain, 1):
                block("analysis_run_wrong", "two runs of the same entity overlap or touch, so they are one run")
                return


def _people_with_a_run(rows, intent, contract, complete, block) -> None:
    for row in rows:
        if not _whole(row["analysis_0"]) or int(row["analysis_0"]) < 0:
            block("analysis_run_wrong", "a count of people with a run is not a whole number of at least 0")
            return


def _cohort_retention(rows, intent, contract, complete, block) -> None:
    outer = _outer(intent)
    for row in rows:
        offset, share = row["analysis_1"], _num(row["analysis_2"])
        if row["analysis_0"] is None or not _whole(offset) or int(offset) < 0:
            block("analysis_retention_wrong", "a cohort has no period, or an offset that is not a whole number of periods of at least 0")
            return
        if share is None or not share.is_finite() or not Decimal(0) < share <= Decimal(1) + _ABS_TOLERANCE:
            block("analysis_retention_wrong", "a retained share is not above 0 and at most 1")
            return
        if int(offset) == 0 and abs(share - 1) > _ABS_TOLERANCE:
            block("analysis_retention_wrong", "a cohort's own period does not hold the whole cohort")
            return
    if complete:
        cohorts = {tuple(row[c] for c in [*outer, "analysis_0"]) for row in rows}
        starts = {tuple(row[c] for c in [*outer, "analysis_0"]) for row in rows if _whole(row["analysis_1"]) and int(row["analysis_1"]) == 0}
        if cohorts != starts:
            block("analysis_retention_wrong", "a cohort has later periods but not its own")


def _state_transition(rows, intent, contract, complete, block) -> None:
    rule = next(t for t in contract.state_transitions if t.id == intent.analysis.transition_id)
    allowed: dict[Any, set[Any]] = defaultdict(set)
    cases: dict[Any, int] = defaultdict(int)
    for line in rule.transitions:
        allowed[line.from_state].add(line.to_state)
        cases[line.from_state] += 1
    for row in rows:
        before, after, count = row["analysis_0"], row["analysis_1"], row["analysis_2"]
        if not _whole(count) or int(count) < 1:
            block("analysis_transition_wrong", "a transition count is not a positive whole number")
            return
        # An entity not in the state table had an event (it exists only through one), so it has one case; any other old state has two.
        possible = allowed[before] | ({None} if cases[before] < (1 if before is None else 2) else set())
        if after not in possible:
            block("analysis_transition_wrong", "a new state is not one the certified mapping allows for its old state")
            return


_CHECKS = {
    "having": _having,
    "rank": _rank,
    "top_n_within": _top_n_within,
    "share_of_total": _share_of_total,
    "running_total": _running_total,
    "change_vs_previous": _change_vs_previous,
    "compare_snapshots": _compare_snapshots,
    "consecutive_periods": _consecutive_periods,
    "consecutive_periods:people": _people_with_a_run,
    "cohort_retention": _cohort_retention,
    "state_transition": _state_transition,
}


# ---- helpers ----------------------------------------------------------------------------------------------------------------------------------


def _check_ranks(rows, intent, complete, block, *, code: str) -> None:
    """RANK() with NULLS LAST: 1 plus the number of strictly better values in the partition; no value is worse than any value."""
    a = intent.analysis
    metric = _metric_column(intent, a.metric_id)
    descending = (a.direction or "desc") == "desc"

    def better(x: Decimal | None, y: Decimal | None) -> bool:
        if x is None:
            return False
        if y is None:
            return True
        return x > y if descending else x < y

    for partition in _partitions(rows, _partition_columns(intent, a.partition_dimension_id)).values():
        values = [_num(r[metric]) for r in partition]
        ranks = [r["analysis_0"] for r in partition]
        if not all(_whole(rank) and int(rank) >= 1 for rank in ranks):
            block(code, "a rank is not a positive whole number")
            return
        for i, (value, rank) in enumerate(zip(values, ranks, strict=True)):
            if complete and int(rank) != 1 + sum(better(other, value) for other in values):
                block(code, "a rank is not one plus the number of better values in its partition")
                return
            for other, other_rank in zip(values[i + 1:], ranks[i + 1:], strict=True):
                if (better(value, other) and not rank < other_rank) or (better(other, value) and not other_rank < rank) or (
                        not better(value, other) and not better(other, value) and rank != other_rank):
                    block(code, "a better value does not have a better rank, or a tie does not share one")
                    return


def _metric(contract: SemanticContract, metric_id: str):
    return next(m for m in contract.metrics if m.id == metric_id)


def _metric_column(intent: AnalyticalIntent, metric_id: str) -> str:
    return f"metric_{[m.metric_id for m in intent.metrics].index(metric_id)}"


def _dimension_column(intent: AnalyticalIntent, dimension_id: str) -> str:
    return f"dimension_{[g.dimension_id for g in intent.group_by].index(dimension_id)}"


def _dimension_columns(intent: AnalyticalIntent) -> list[str]:
    return [f"dimension_{i}" for i in range(len(intent.group_by))]


def _others(intent: AnalyticalIntent, dimension_id: str | None) -> list[str]:
    excluded = _dimension_column(intent, dimension_id) if dimension_id else None
    return [c for c in _dimension_columns(intent) if c != excluded]


def _partition_columns(intent: AnalyticalIntent, dimension_id: str | None) -> list[str]:
    return [_dimension_column(intent, dimension_id)] if dimension_id else []


def _partitions(rows, columns: list[str]) -> dict[tuple, list[dict]]:
    out: dict[tuple, list[dict]] = defaultdict(list)
    for row in rows:
        out[tuple(_hashable(row[c]) for c in columns)].append(row)
    return out


def _grain(intent: AnalyticalIntent, dimension_id: str) -> str:
    return next(g.time_granularity for g in intent.group_by if g.dimension_id == dimension_id)


def _step(moment: Any, grain: str, periods: int) -> Any:
    """`moment` moved forward by whole periods of `grain` (the compiler's period starts, so a month is always on its first day)."""
    if grain in ("day", "week"):
        return moment + timedelta(days=periods * (7 if grain == "week" else 1))
    months = periods * {"month": 1, "quarter": 3, "year": 12}[grain]
    index = moment.year * 12 + moment.month - 1 + months
    return moment.replace(year=index // 12, month=index % 12 + 1)


def _order_key(value: Any) -> tuple:
    return (value is None, value if value is not None else 0)


def _hashable(value: Any) -> Any:
    return value if isinstance(value, (str, int, float, Decimal, bool, date, datetime)) or value is None else str(value)


def _num(value: Any) -> Decimal | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return Decimal(int(value))
    if isinstance(value, float) and not math.isfinite(value):
        return Decimal("NaN")
    try:
        return value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, ValueError):
        return Decimal("NaN")


def _whole(value: Any) -> bool:
    number = _num(value)
    return number is not None and number.is_finite() and number == number.to_integral_value()


def _same(left: Decimal | None, right: Decimal | None) -> bool:
    if left is None or right is None:
        return left is None and right is None
    if not (left.is_finite() and right.is_finite()):
        return False
    return abs(left - right) <= max(_ABS_TOLERANCE, max(abs(left), abs(right)) * _REL_TOLERANCE)


def _compare(value: Decimal, comparison: str, threshold: Decimal) -> bool:
    return {
        "equals": value == threshold,
        "not_equals": value != threshold,
        "greater_than": value > threshold,
        "greater_than_or_equal": value >= threshold,
        "less_than": value < threshold,
        "less_than_or_equal": value <= threshold,
    }[comparison]
