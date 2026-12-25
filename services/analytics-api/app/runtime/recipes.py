"""A certified recipe: compare one additive metric over two periods and say where the change is concentrated.

Approved for DuckDB and Online Retail II (program file `compare_periods_recipe`; design in docs/design/WHY_DID_IT_MOVE_RECIPE.md).

A recipe is a fixed procedure over questions the product already answers. Every step here is an ordinary governed run (the intent is
validated against the certified contract, then policy, cost checks, the deterministic compiler, execution and evidence); no model writes
SQL or chooses a step. The only thing computed here is subtraction and ranking of verified result rows, and each piece names the run it
came from. The recipe never says why a number moved, only where the change is.
"""

from __future__ import annotations

from calendar import monthrange
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Callable

from app.runtime.analyze_service import GovernedAnalyzeService, ServiceError, metric_units
from app.security import caller_kind
from packages.platform_contracts.analytics_intent import AnalyticalIntent

RECIPE_ID = "compare_periods"
ADDITIVE = {"sum", "count"}  # the change of an average, ratio or distinct count is not the sum of the changes of its rows
MOVERS = 5
MAX_ROWS = 1_000  # the intent's own row limit: a breakdown with more values than this cannot be compared completely, so it is left out
CLOSE = Decimal("0.005")


class RecipeError(Exception):
    """A refusal with a stable code; `status` is the HTTP status the API answers with."""

    def __init__(self, status: int, code: str, detail: str = "") -> None:
        self.status, self.code, self.detail = status, code, detail
        super().__init__(code)


@dataclass(frozen=True)
class Period:
    start: datetime
    end: datetime  # exclusive


def _midnight(value: datetime) -> bool:
    return (value.hour, value.minute, value.second, value.microsecond) == (0, 0, 0, 0)


def _months_back(value: datetime, months: int) -> datetime:
    index = value.year * 12 + (value.month - 1) - months
    year, month = divmod(index, 12)
    return value.replace(year=year, month=month + 1, day=min(value.day, monthrange(year, month + 1)[1]))


def current_period(time_range: Any) -> Period:
    """The question's period as `[start, end)`, day aligned. Anything looser is refused: a comparison needs two periods of the same length."""
    if time_range is None or time_range.start is None or time_range.end is None:
        raise RecipeError(422, "needs_a_period", "The question has no period with a start and an end.")
    start, end = time_range.start, time_range.end
    if time_range.inclusive_end:
        if (end.hour, end.minute, end.second) != (23, 59, 59):
            raise RecipeError(422, "period_not_day_aligned", "The period must run to the end of a day.")
        end = (end + timedelta(seconds=1)).replace(microsecond=0)
    if not (_midnight(start) and _midnight(end)) or end <= start:
        raise RecipeError(422, "period_not_day_aligned", "The period must start and end at midnight, with the end after the start.")
    return Period(start, end)


def previous_period(period: Period) -> Period:
    """The period of the same length just before: the previous whole months for a calendar-month period, else the same number of days."""
    s, e = period.start, period.end
    if s.day == 1 and e.day == 1:
        months = (e.year - s.year) * 12 + e.month - s.month
        return Period(_months_back(s, months), s)
    return Period(s - (e - s), s)


def _decimal(value: Any) -> Decimal | None:
    try:
        return Decimal(str(value).replace(",", ""))
    except (InvalidOperation, ValueError):
        return None


def _label(value: Any) -> str:
    return "(blank)" if value is None else str(value)


@dataclass
class _Step:
    kind: str  # "total" or "breakdown"
    period: str  # "previous" or "current"
    dimension_id: str | None
    intent: dict[str, Any]


class RecipeService:
    """Runs the compare-periods recipe for a person who has an answered, single-total question with a period."""

    def __init__(self, service: GovernedAnalyzeService, contracts_for: Callable[[str], Any]) -> None:
        self.service = service
        self.contracts_for = contracts_for  # tenant id -> certified contracts

    # ---- the plan, without running anything ----

    def plan(self, identity, *, purpose: str, base_run_id: str) -> dict[str, Any]:
        """What the recipe would compare and break down by, for the person to confirm. Runs nothing."""
        base = self._base(identity, purpose, base_run_id)
        return {
            "recipe": RECIPE_ID,
            "metric_id": base.metric_id,
            "metric_label": base.metric_label,
            "current": _period_json(base.current),
            "previous": _period_json(base.previous),
            "dimensions": [{"dimension_id": d, "label": base.dimension_labels[d]} for d in base.dimensions],
            "steps": 1 + 2 * len(base.dimensions),
        }

    # ---- running it ----

    def compare_periods(self, identity, *, purpose: str, idempotency_key: str, base_run_id: str) -> dict[str, Any]:
        base = self._base(identity, purpose, base_run_id)
        steps = [_Step("total", "previous", None, _with_period(base.intent, base.previous))]
        for dimension_id in base.dimensions:
            for name, period in (("current", base.current), ("previous", base.previous)):
                steps.append(_Step("breakdown", name, dimension_id, _with_group(_with_period(base.intent, period), dimension_id)))
        answers: dict[tuple[str, str | None], Any] = {}
        runs: list[dict[str, Any]] = []
        for number, step in enumerate(steps, 1):
            response = self._run(identity, purpose, f"{idempotency_key}-s{number}", step, base)
            answer = response.outcome
            if getattr(answer, "outcome", None) != "answer" or answer.result is None or getattr(answer, "certified", True) is False:
                raise RecipeError(422, "step_not_answered", getattr(answer, "reason_code", None) or getattr(response, "state", "unknown"))
            answers[(step.period, step.dimension_id)] = answer
            runs.append({"run_id": response.run_id, "what": _what(step, base), "fingerprint": answer.evidence.result_fingerprint})
        cur_total = base.total_current
        prev_total = _single_value(answers[("previous", None)])
        if prev_total is None:
            raise RecipeError(422, "step_not_answered", "no total for the earlier period")
        change = cur_total - prev_total
        breakdowns, skipped = [], []
        for dimension_id in base.dimensions:
            outcome = _breakdown(answers[("current", dimension_id)], answers[("previous", dimension_id)], cur_total, prev_total)
            if isinstance(outcome, str):
                skipped.append({"dimension_id": dimension_id, "label": base.dimension_labels[dimension_id], "reason": outcome})
            else:
                breakdowns.append({"dimension_id": dimension_id, "label": base.dimension_labels[dimension_id], **outcome})
        limits = [
            "This says where the change is concentrated, not why it happened.",
            "If the later period is the most recent one, it may be only partly covered, which can make a fall look bigger than it is.",
        ]
        return {
            "recipe": RECIPE_ID,
            "metric_id": base.metric_id,
            "metric_label": base.metric_label,
            "unit": next(iter(metric_units(base.contracts, base.intent)), None),
            "current": {**_period_json(base.current), "value": str(cur_total), "run_id": base.run_id},
            "previous": {**_period_json(base.previous), "value": str(prev_total), "run_id": runs[0]["run_id"]},
            "change": str(change),
            "change_percent": None if prev_total == 0 else str((change / abs(prev_total) * 100).quantize(Decimal("0.1"))),
            "applied": base.applied,
            "breakdowns": breakdowns,
            "skipped": skipped,
            "limits": limits,
            "steps": [{"run_id": base.run_id, "what": f"{base.metric_label} for the later period (your answered question)", "fingerprint": base.fingerprint}] + runs,
        }

    # ---- internals ----

    def _base(self, identity, purpose: str, run_id: str):
        if caller_kind(identity) != "human":
            raise RecipeError(403, "human_required")  # the person confirms the comparison; an agent cannot confirm for them
        try:
            self.service._authorize(identity, purpose)
            state = self.service._load(run_id, identity.tenant_id, purpose)
        except ServiceError as exc:
            raise RecipeError(exc.status, exc.code) from exc
        except Exception as exc:  # noqa: BLE001 - an unknown run is "not found", never an unhandled 500
            raise RecipeError(404, "run_not_found") from exc
        if state.request_id.split(":", 1)[0] != _tag(identity):
            raise RecipeError(403, "not_run_requester")
        response = self.service.status(identity, purpose=purpose, run_id=run_id)
        answer = response.outcome
        if response.state != "terminal" or getattr(answer, "outcome", None) != "answer" or answer.result is None or not state.intent:
            raise RecipeError(409, "run_not_answered")
        if getattr(answer, "certified", True) is False:  # recipes use certified answers only (two_answer_paths_design, decision 4)
            raise RecipeError(409, "not_certified", "Comparisons use certified answers only; this is a standard answer.")
        intent = AnalyticalIntent.model_validate(state.intent)
        if len(intent.metrics) != 1:
            raise RecipeError(422, "one_metric_only")
        if intent.group_by:
            raise RecipeError(422, "needs_a_single_total", "Ask for one total over a period first; the recipe adds the breakdowns.")
        contracts = self.contracts_for(identity.tenant_id)
        try:
            contract = contracts.get_certified(intent.semantic_contract.contract_id, intent.semantic_contract.contract_version).contract
        except LookupError as exc:
            raise RecipeError(422, "contract_not_certified") from exc
        metric = next((m for m in contract.metrics if m.id == intent.metrics[0].metric_id), None)
        if metric is None or metric.aggregation not in ADDITIVE:
            raise RecipeError(422, "metric_not_additive", "Only sums and counts of rows can be compared this way.")
        current = current_period(intent.time_range)
        total = _single_value(answer)
        if total is None:
            raise RecipeError(422, "run_not_answered", "The answer is not a single number.")
        fixed = {f.field_id for f in intent.filters if f.operator in {"equals", "in"}}
        dimensions, labels = [], {}
        for dim in contract.dimensions:
            field = next((f for f in contract.fields if f.id == dim.field_id), None)
            if dim.dimension_type != "categorical" or field is None or field.classification in {"restricted", "confidential"} or dim.field_id in fixed:
                continue
            dimensions.append(dim.id)
            labels[dim.id] = dim.display_name or dim.id.replace("_", " ")
        applied = [{"field_id": f.field_id, "operator": f.operator, "values": list(f.values)} for f in intent.filters]
        return _Base(
            run_id=run_id, intent=intent.model_dump(mode="json", exclude_none=True), contracts=contracts, metric_id=metric.id,
            metric_label=metric.display_name or metric.id.replace("_", " "), current=current, previous=previous_period(current),
            total_current=total, dimensions=dimensions, dimension_labels=labels, applied=applied,
            fingerprint=answer.evidence.result_fingerprint,
        )

    def _run(self, identity, purpose: str, key: str, step: _Step, base):
        contract = base.contracts.get_certified(step.intent["semantic_contract"]["contract_id"], step.intent["semantic_contract"]["contract_version"]).contract
        text = _describe(step.intent, contract)
        try:
            response = self.service.analyze_prepared(identity, purpose=purpose, idempotency_key=key, request_text=text, intent=step.intent)
        except ServiceError as exc:
            raise RecipeError(exc.status, exc.code) from exc
        if response.state == "waiting_clarification":  # the person already confirmed this comparison; the derived reading is the same one
            (question,) = response.outcome.questions
            if question.id != "interpretation" or not question.choices:
                raise RecipeError(422, "step_not_answered", "a step needed an answer the recipe cannot give")
            response = self.service.clarify(identity, purpose=purpose, run_id=response.run_id, ambiguity_code="interpretation", selected_id=question.choices[0].id, _standard=False)
        return response


@dataclass
class _Base:
    run_id: str
    intent: dict[str, Any]
    contracts: Any
    metric_id: str
    metric_label: str
    current: Period
    previous: Period
    total_current: Decimal
    dimensions: list[str]
    dimension_labels: dict[str, str]
    applied: list[dict[str, Any]]
    fingerprint: str | None


def _tag(identity) -> str:
    from app.runtime.analyze_service import _tag as tag

    return tag(identity)


def _period_json(period: Period) -> dict[str, str]:
    return {"start": period.start.isoformat(), "end": period.end.isoformat()}


def _with_period(intent: dict[str, Any], period: Period) -> dict[str, Any]:
    out = {**intent, "time_range": {**intent["time_range"], "start": period.start.isoformat(), "end": period.end.isoformat(), "inclusive_end": False}}
    out.pop("sort", None)
    return out


def _with_group(intent: dict[str, Any], dimension_id: str) -> dict[str, Any]:
    return {**intent, "group_by": [{"dimension_id": dimension_id}], "limit": MAX_ROWS}


def _describe(intent: dict[str, Any], contract) -> str:
    from app.runtime.ontology_node import describe_interpretation

    return describe_interpretation(AnalyticalIntent.model_validate({**intent, "query_id": "recipe", "tenant_id": contract.tenant_id}), contract)


def _what(step: _Step, base: _Base) -> str:
    when = "the later period" if step.period == "current" else "the earlier period"
    if step.kind == "total":
        return f"{base.metric_label} for {when}"
    return f"{base.metric_label} by {base.dimension_labels[step.dimension_id or '']} for {when}"


def _single_value(answer) -> Decimal | None:
    rows = answer.result.rows if answer.result else []
    return _decimal(rows[0][-1]) if len(rows) == 1 and rows[0] and _decimal(rows[0][-1]) is not None else None


def _rows(answer) -> tuple[dict[str, Decimal], bool] | None:
    """`{value: amount}` for a one-dimension answer, and whether every row of the result was returned."""
    table = answer.result
    if table is None or any(len(row) != 2 or _decimal(row[1]) is None for row in table.rows):
        return None
    out: dict[str, Decimal] = {}
    for row in table.rows:
        key = _label(row[0])
        if key in out:
            return None
        out[key] = _decimal(row[1])  # type: ignore[assignment]
    return out, table.row_count <= len(table.rows) < MAX_ROWS  # a result at the row limit may have been cut off: the count alone cannot tell


def _breakdown(cur_answer, prev_answer, cur_total: Decimal, prev_total: Decimal) -> dict[str, Any] | str:
    """The movers of one dimension, or the reason it cannot be compared completely (never a partial or a guessed comparison)."""
    cur, prev = _rows(cur_answer), _rows(prev_answer)
    if cur is None or prev is None:
        return "not_a_plain_breakdown"
    if not (cur[1] and prev[1]):
        return "too_many_values"
    cur_map, prev_map = cur[0], prev[0]
    if abs(sum(cur_map.values(), Decimal(0)) - cur_total) > CLOSE or abs(sum(prev_map.values(), Decimal(0)) - prev_total) > CLOSE:
        return "does_not_add_up"  # the rows do not sum to the verified total, so a share of the change would be wrong
    total_change = cur_total - prev_total
    rows = []
    for key in sorted(set(cur_map) | set(prev_map)):
        before, after = prev_map.get(key, Decimal(0)), cur_map.get(key, Decimal(0))
        rows.append({"value": key, "previous": before, "current": after, "change": after - before})
    rows.sort(key=lambda r: (-abs(r["change"]), r["value"]))
    movers, rest = rows[:MOVERS], rows[MOVERS:]

    def share(amount: Decimal) -> str | None:
        if total_change == 0:
            return None
        percent = (amount / total_change * 100).quantize(Decimal("0.1"))
        return str(abs(percent) if percent == 0 else percent)  # never "-0.0"

    other = sum((r["change"] for r in rest), Decimal(0))
    return {
        "movers": [{"value": r["value"], "previous": str(r["previous"]), "current": str(r["current"]), "change": str(r["change"]), "share_of_change": share(r["change"])} for r in movers],
        "other": {"rows": len(rest), "change": str(other), "share_of_change": share(other)},
        "rows_compared": len(rows),
    }
