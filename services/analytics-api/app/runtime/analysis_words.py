"""Plain words for an analysis operator and its parameters (WP-E6), for the "I read this as…" confirmation and the answer's evidence.

Built only from the certified contract's names and the intent's own parameters (a threshold, N, two periods), never from warehouse data and never
by a model call. Example: "each product's share of the total sales amount within each country".
"""

from __future__ import annotations

from app.compiler.restricted_keys import MIN_PEOPLE_PER_GROUP, SUPPRESSED_REASON, is_restricted_dimension
from packages.platform_contracts.analytics_intent import AnalyticalIntent
from packages.platform_contracts.semantic import SemanticContract

_COMPARISONS = {
    "equals": "equal to", "not_equals": "not equal to", "greater_than": "more than", "greater_than_or_equal": "at least",
    "less_than": "less than", "less_than_or_equal": "at most",
}
_PREVIOUS = {
    "recorded_period": "the last {grain} that has data, however long before",
    "calendar_period": "the {grain} just before on the calendar, and nothing when that {grain} has no data",
}
MAX_CHARS = 500


def describe_analysis(intent: AnalyticalIntent, contract: SemanticContract) -> str | None:
    """The operator in words, or None for an intent without one."""
    a = intent.analysis
    if a is None:
        return None
    metrics = {m.id: m for m in contract.metrics}
    dimensions = {d.id: d for d in contract.dimensions}

    def name(item, fallback: str) -> str:
        return (getattr(item, "display_name", None) or fallback.replace("_", " "))[:80].lower()

    def metric() -> str:
        return name(metrics.get(a.metric_id), a.metric_id)

    def dim(dimension_id: str) -> str:
        return name(dimensions.get(dimension_id), dimension_id)

    def groups(excluding: str | None = None) -> str:
        names = [dim(g.dimension_id) for g in intent.group_by if g.dimension_id != excluding]
        return " and ".join(names) if names else "group"

    def grain(dimension_id: str) -> str:
        return next((g.time_granularity for g in intent.group_by if g.dimension_id == dimension_id), None) or "period"

    def within(partition: str | None, otherwise: str) -> str:
        return f"within each {dim(partition)}" if partition else otherwise

    operator = a.operator
    if operator == "having":
        text = f"keeping only the {groups()} groups whose {metric()} is {_COMPARISONS[a.comparison]} {_number(a.value)}"
    elif operator == "top_n_within":
        side = "top" if (a.direction or "desc") == "desc" else "bottom"
        text = (f"the {side} {a.n} {groups(a.partition_dimension_id)} by {metric()} {within(a.partition_dimension_id, 'overall')}"
                " (groups tied at the cut are all kept)")
    elif operator == "share_of_total":
        text = f"each {groups(a.partition_dimension_id)}'s share of the total {metric()} {within(a.partition_dimension_id, 'across everything')}"
    elif operator == "running_total":
        others = groups(a.order_dimension_id) if len(intent.group_by) > 1 else None
        text = f"the running total of {metric()} by {dim(a.order_dimension_id)} ({grain(a.order_dimension_id)})"
        text += f", starting again for each {others}" if others else ""
    elif operator == "rank":
        order = "highest" if (a.direction or "desc") == "desc" else "lowest"
        text = f"each {groups(a.partition_dimension_id)} ranked by {metric()}, {order} first, {within(a.partition_dimension_id, 'overall')} (ties share a rank)"
    elif operator == "change_vs_previous":
        g = grain(a.order_dimension_id)
        rule = metrics[a.metric_id].change_rule if a.metric_id in metrics else None
        text = f"the change in {metric()} from the previous {g}"
        if len(intent.group_by) > 1:
            text += f", for each {groups(a.order_dimension_id)}"
        if rule is not None:
            text += f"; the previous {g} is {_PREVIOUS[rule.previous].format(grain=g)}"
            text += "; a previous value of zero gives no percent change" + (", marked n/a" if rule.on_zero == "not_applicable" else "")
    elif operator == "compare_snapshots":
        g = grain(a.order_dimension_id)
        text = (f"{metric()} in the {g} of {a.first_period.date().isoformat()} compared with the {g} of {a.second_period.date().isoformat()}"
                + (f", for each {groups(a.order_dimension_id)}, including those found in only one of the two" if len(intent.group_by) > 1 else ""))
    elif operator == "consecutive_periods" and is_restricted_dimension(contract, a.entity_dimension_id):
        g = grain(a.order_dimension_id)
        others = [dim(x.dimension_id) for x in intent.group_by if x.dimension_id not in (a.order_dimension_id, a.entity_dimension_id)]
        text = f"how many {dim(a.entity_dimension_id)}s had a run of at least {a.min_run} {g}s in a row with any row"
        text += f", for each {' and '.join(others)}" if others else ""
        text += (f" (each {dim(a.entity_dimension_id)} is counted, never shown; a group is left out when {SUPPRESSED_REASON} had a run, unless none "
                 f"did and the group itself has at least {MIN_PEOPLE_PER_GROUP})")
    elif operator == "consecutive_periods":
        g = grain(a.order_dimension_id)
        text = f"the runs of at least {a.min_run} {g}s in a row in which each {dim(a.entity_dimension_id)} has any row"
    elif operator == "cohort_retention":
        g = grain(a.order_dimension_id)
        others = [dim(x.dimension_id) for x in intent.group_by if x.dimension_id not in (a.order_dimension_id, a.entity_dimension_id)]
        who = dim(a.entity_dimension_id)
        text = (f"{who}s grouped into cohorts by the {g} of their first row, and for each cohort the share still with a row each {g} after "
                f"(offset 0 is the cohort's own {g}; a {g} in which nobody in the cohort had a row is left out)")
        text += f", for each {' and '.join(others)}" if others else ""
        if is_restricted_dimension(contract, a.entity_dimension_id):
            text += f"; each {who} is counted, never shown, and a {g} in which {SUPPRESSED_REASON} of a cohort still had a row is left out"
    elif operator == "state_transition":
        text = f"how many moved from each state to each state, under the certified rule {a.transition_id.replace('_', ' ')}"
    else:
        text = operator.replace("_", " ")
    return text[:MAX_CHARS]


def _number(value: float | int | None) -> str:
    if value is None:
        return ""
    return str(int(value)) if float(value).is_integer() else str(value)
