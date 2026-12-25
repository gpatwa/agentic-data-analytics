"""Identity-bound start, status, clarify, and review-resume operations for governed runs (ADS-045).

The service owns no business logic: it derives a deterministic run from the caller's
idempotency key, drives the injected graph runner, and maps the persisted run state to the
public v2 outcome. Run access is always scoped by tenant and purpose; clarification is bound
to the original requester; review decisions go through the control store's identity checks.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Protocol

from sqlalchemy.exc import IntegrityError

from app.execution.explanation import Explanation
from app.execution.gateway import ExecutionResult
from app.execution.result_validation import _canonical
from app.runtime.bootstrap import BootstrapRequest
from app.runtime.clarification import ClarificationError, resume_clarification
from app.runtime.control_store import ControlStore, ControlStoreError, LeaseUnavailable, StaleWorkerError
from app.runtime.graph_runner import AgentGraphRunner, GraphRunError
from app.runtime.run_start import SnapshotSelectionError
from app.runtime.usage_limits import MODEL_SPEND_EXHAUSTED, UsageLimiter, UsageLimitExceeded
from app.security.identity import caller_kind
from packages.platform_contracts.agent_runtime import AgentRunState
from packages.platform_contracts.agent_tools import FixQueryResult
from packages.platform_contracts.analytics_planning import AnalyticsClarificationState
from packages.platform_contracts.analytics_v2 import (
    AnalyticsAnswerOutcome,
    AnalyticsClaim,
    AnalyticsClarificationChoice,
    AnalyticsClarificationQuestion,
    AnalyticsClarifyOutcome,
    AnalyticsFailedOutcome,
    AnalyticsRefuseOutcome,
    AnalyticsResultTable,
    AnalyticsReviewOutcome,
    AnalyticsVisualization,
)
from packages.platform_contracts.analytics_v2_api import AnalyzeRunResponse
from packages.platform_contracts.review import REVIEWER_GROUP
from packages.platform_contracts.security import AnalyticsIdentity

_KEY = re.compile(r"^[A-Za-z0-9._:-]{8,128}$")


def _choice_label(code: str, choice: str) -> str:
    if code == "interpretation":
        return "No, that is not what I meant" if choice == "none" else "Yes, that is what I meant"
    return choice


class ServiceError(Exception):
    """A request-level failure; `code` is stable and `status` is the HTTP status to use."""

    def __init__(self, status: int, code: str, *, detail: str | None = None, retry_after_seconds: int | None = None) -> None:
        self.status, self.code = status, code
        self.detail = detail  # plain words for the person, where the code alone would not say enough (a usage limit)
        self.retry_after_seconds = retry_after_seconds
        super().__init__(code)


def _limited(exc: UsageLimitExceeded) -> ServiceError:
    return ServiceError(429, exc.code, detail=exc.message, retry_after_seconds=exc.retry_after_seconds)


@dataclass(frozen=True)
class AnswerMaterial:
    result: ExecutionResult
    explanation: Explanation
    limits: tuple[dict[str, Any], ...] = ()  # the metric's own built-in limits, read from the certified contract by the source that holds it (see built_in_limits)
    units: tuple[dict[str, Any], ...] = ()  # the unit each asked-for metric states in its certified contract (see metric_units); empty when it states none
    joins: tuple[str, ...] = ()  # the certified joins the compiled query used (see applied_joins); empty for a one-table answer
    analysis: tuple[str, str] | None = None  # the operator in plain words and what its result check established (see analysis_evidence)


class AnswerSource(Protocol):
    def answer_for(self, state: AgentRunState) -> AnswerMaterial | None: ...


class RunnerFactory(Protocol):
    def __call__(self, identity: AnalyticsIdentity, request: BootstrapRequest) -> AgentGraphRunner: ...


StateFactory = Callable[[BootstrapRequest, str, str], AgentRunState]
"""(request, run_id, purpose) -> initial run state; raises ServiceError when no snapshot is usable."""


class GovernedAnalyzeService:
    def __init__(
        self,
        store: ControlStore,
        *,
        runner_factory: RunnerFactory,
        state_factory: StateFactory,
        answers: AnswerSource,
        sealer: Any = None,
        now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
        run_id_key: bytes | None = None,
        require_run_id_key: bool = False,
        refusal_recorder: Callable[..., Any] | None = None,
        standard: Any = None,
        usage: UsageLimiter | None = None,
    ) -> None:
        if require_run_id_key and (run_id_key is None or len(run_id_key) < 32):
            # F-02: without a server-side key, anyone who knows a colleague's user ID and idempotency key can compute the run ID.
            raise ValueError("run_id_key (at least 32 bytes, from the secret store) is required in this environment")
        self.store, self.runner_factory, self.state_factory, self.answers, self.now = (
            store,
            runner_factory,
            state_factory,
            answers,
            now,
        )
        self.sealer = sealer
        self._run_id_key = run_id_key
        self.refusal_recorder = refusal_recorder  # optional hook: counts coverage refusals by salted word hash (E3); never stores words
        self.standard = standard  # a StandardAnswerService (app.runtime.standard_answers), or None: no standard answers at all
        self.usage = usage  # rate and spend limits (pilot bar): a new question is counted before it starts; None is no limit (tests only)

    # ---- operations ----

    def analyze_prepared(
        self, identity: AnalyticsIdentity, *, purpose: str, idempotency_key: str, request_text: str, intent: dict[str, Any]
    ) -> AnalyzeRunResponse:
        """Start a run from an intent the product itself derived (a recipe step), skipping only the model's reading of a question. Everything after
        that is the ordinary path: the intent is validated against the certified contract, then policy, cost, compile, execute, checks and evidence."""
        return self.analyze(identity, purpose=purpose, idempotency_key=idempotency_key, request_text=request_text, _prepared=intent)

    def analyze(
        self, identity: AnalyticsIdentity, *, purpose: str, idempotency_key: str, request_text: str, _prepared: dict[str, Any] | None = None
    ) -> AnalyzeRunResponse:
        self._authorize(identity, purpose)
        if not _KEY.match(idempotency_key or ""):
            raise ServiceError(400, "invalid_idempotency_key")
        run_id = self.run_id_for(identity, purpose, idempotency_key)
        request = BootstrapRequest(
            request_id=f"{_tag(identity)}:{idempotency_key}", request_text=request_text, identity=identity
        )
        existing = self._load(run_id, identity.tenant_id, purpose, missing_ok=True)
        if existing is None:
            if self.usage is not None and _prepared is None:  # a recipe step reads no question with the model; a replay is not a new question
                try:
                    self.usage.admit_question(identity.tenant_id, _tag(identity))
                except UsageLimitExceeded as exc:
                    raise _limited(exc) from exc
            try:
                state = self.state_factory(request, run_id, purpose)
            except SnapshotSelectionError as exc:
                forbidden = exc.code in {"snapshot_tenant_mismatch", "purpose_not_authorized"}
                raise ServiceError(403 if forbidden else 503, exc.code) from exc
            except Exception as exc:  # noqa: BLE001 - a dead context provider is "unavailable", not an unhandled 500
                raise ServiceError(503, "context_unavailable") from exc
            if _prepared is not None:
                state = state.model_copy(update={"current_node": "resolve", "intent": {**_prepared, "query_id": request.request_id, "tenant_id": identity.tenant_id}})
            try:
                self.runner_factory(identity, request).start(state, owner_id=_owner(), lease_token=_owner())
            except IntegrityError as exc:  # a concurrent duplicate may have won the create race
                existing = self._load(run_id, identity.tenant_id, purpose, missing_ok=True)
                if existing is None:  # not a duplicate create: some other constraint failed
                    raise ServiceError(503, "control_store_conflict") from exc
            except (LeaseUnavailable, StaleWorkerError):
                pass  # another worker holds or took over the run; the response reports its current state
        if existing is not None:
            if (existing.request_text or "").strip() != request_text.strip():
                raise ServiceError(409, "idempotency_key_reused")
            if existing.status == "active":  # recover a run whose worker died; a live lease means "running"
                self._resume(identity, existing)
        return self._respond(identity, self._load(run_id, identity.tenant_id, purpose), make_standard=_prepared is None)

    def run_id_for(self, identity: AnalyticsIdentity, purpose: str, idempotency_key: str) -> str:
        """The run ID for a caller, purpose, and idempotency key.

        With `run_id_key` (a server-side secret) the ID is an HMAC, so another person in the tenant cannot compute a colleague's
        run ID from their user ID and a guessable key. Without it the ID is the plain, derivable hash: acceptable for tests and
        the reference stack, **not for a deployment**.
        """
        if self._run_id_key is None:
            return self.derive_run_id(identity, purpose, idempotency_key)
        material = f"{identity.tenant_id}:{identity.user_id}:{purpose}:{idempotency_key}".encode()
        return hmac.new(self._run_id_key, material, hashlib.sha256).hexdigest()[:32]

    @staticmethod
    def derive_run_id(identity: AnalyticsIdentity, purpose: str, idempotency_key: str) -> str:
        """The deterministic run ID for a caller, purpose, and idempotency key (also used to correlate telemetry)."""
        return hashlib.sha256(
            f"{identity.tenant_id}:{identity.user_id}:{purpose}:{idempotency_key}".encode()
        ).hexdigest()[:32]

    def status(self, identity: AnalyticsIdentity, *, purpose: str, run_id: str) -> AnalyzeRunResponse:
        self._authorize(identity, purpose)
        state = self._load(run_id, identity.tenant_id, purpose)
        if not _is_requester(identity, state) and REVIEWER_GROUP not in identity.groups:
            raise ServiceError(403, "not_run_requester")  # F-05: a colleague cannot read another person's run
        return self._respond(identity, state)

    def fix_query(self, identity: AnalyticsIdentity, *, purpose: str, question: str, sql: str) -> FixQueryResult:
        """A person's own query through the standard path, corrected by the model if needed (WP-A3). Off wherever standard answers are off."""
        self._authorize(identity, purpose)
        try:
            record = self.standard.fix_query(identity.tenant_id, question, sql, person=_tag(identity)) if self.standard is not None else None
        except UsageLimitExceeded as exc:
            raise _limited(exc) from exc
        if record is None:
            raise ServiceError(403, "standard_answers_off")
        corrected = len(record.attempts) > 1
        table = None
        if record.status == "answered" and record.result is not None:
            rows = [[_canonical(v) for v in row[:50]] for row in record.result.rows[:1_000]]
            table = AnalyticsResultTable(columns=list(record.result.columns[:50]), rows=rows, row_count=len(rows))
        return FixQueryResult(
            status=record.status,
            label="corrected query, not certified" if corrected else "your query, not certified",
            corrected=corrected,
            sql=record.sql,
            reading=record.reading,
            reason=record.reason,
            result=table,
            attempts=list(record.attempts),
            model_version=record.model_version,
            prompt_version=record.prompt_version,
        )

    def clarify(
        self, identity: AnalyticsIdentity, *, purpose: str, run_id: str, ambiguity_code: str, selected_id: str, _standard: bool = True
    ) -> AnalyzeRunResponse:
        """`_standard` is False for a recipe step's confirmation: a step never gets a standard answer."""
        self._authorize(identity, purpose)
        if ambiguity_code == "interpretation" and caller_kind(identity) != "human":
            raise ServiceError(403, "human_required")  # an agent must never approve its own interpretation
        state = self._load(run_id, identity.tenant_id, purpose)
        if state.request_id.split(":", 1)[0] != _tag(identity):
            raise ServiceError(403, "not_run_requester")
        if state.status != "waiting_approval" or not state.clarification_state or _review_id(state):
            raise ServiceError(409, "run_not_awaiting_clarification")
        try:
            current = AnalyticsClarificationState.model_validate(state.clarification_state)
            updated = resume_clarification(
                current,
                identity=identity,
                run_id=run_id,
                query_id=current.query_id,
                purpose=purpose,
                ambiguity_code=ambiguity_code,
                selected_id=selected_id,
            )
        except (ClarificationError, ValueError) as exc:
            raise ServiceError(422, "invalid_clarification") from exc
        self._resume(identity, state, {"clarification_state": updated.model_dump(mode="json")})
        return self._respond(identity, self._load(run_id, identity.tenant_id, purpose), make_standard=_standard)

    def decide_review(
        self,
        identity: AnalyticsIdentity,
        *,
        purpose: str,
        run_id: str,
        decision: str,
        plan_fingerprint: str,
        note: str | None,
    ) -> AnalyzeRunResponse:
        self._authorize(identity, purpose)
        if REVIEWER_GROUP not in identity.groups:
            raise ServiceError(
                403, "reviewer_role_required"
            )  # only the reviewer group decides; the requester never does
        state = self._load(run_id, identity.tenant_id, purpose)
        review_id = _review_id(state)
        if state.status != "waiting_approval" or not review_id:
            raise ServiceError(409, "run_not_awaiting_review")
        try:
            self.store.resolve_review(
                review_id,
                tenant_id=identity.tenant_id,
                purpose=purpose,
                identity=identity,
                decision=decision,
                plan_fingerprint=plan_fingerprint,
                note=note,
                now=self.now(),
            )
        except StaleWorkerError as exc:
            raise ServiceError(409, "review_stale") from exc
        except ControlStoreError as exc:
            raise ServiceError(403, "review_not_permitted") from exc
        self._resume(identity, state)
        return self._respond(identity, self._load(run_id, identity.tenant_id, purpose))

    # ---- internals ----

    @staticmethod
    def _authorize(identity: AnalyticsIdentity, purpose: str) -> None:
        if purpose not in identity.purposes:
            raise ServiceError(403, "purpose_not_authorized")

    def _load(self, run_id: str, tenant_id: str, purpose: str, *, missing_ok: bool = False) -> AgentRunState | None:
        try:
            return self.store.load_latest_checkpoint(run_id=run_id, tenant_id=tenant_id, purpose=purpose)
        except ControlStoreError as exc:
            if missing_ok:
                return None
            raise ServiceError(404, "run_not_found") from exc

    def _resume(self, identity: AnalyticsIdentity, state: AgentRunState, payload: dict[str, Any] | None = None) -> None:
        request = BootstrapRequest(
            request_id=state.request_id, request_text=state.request_text or "   ", identity=identity
        )
        try:
            self.runner_factory(identity, request).resume(
                run_id=state.run_id,
                tenant_id=state.tenant_id,
                purpose=state.purpose,
                owner_id=_owner(),
                lease_token=_owner(),
                resume_payload=payload,
            )
        except (LeaseUnavailable, StaleWorkerError):
            pass  # another worker is advancing it, or took it over from this one; the response reports its state
        except GraphRunError as exc:
            raise ServiceError(409, "run_not_resumable") from exc

    def _respond(self, identity: AnalyticsIdentity, state: AgentRunState, *, make_standard: bool = False) -> AnalyzeRunResponse:
        """The public outcome for a run. `make_standard` is True only where a person's own question reaches its end (analyze and clarify, never a recipe
        step): a refusal for lack of certified coverage may then get a standard answer. Status reads only return one already made."""
        base = {
            "query_id": state.request_id,
            "tenant_id": state.tenant_id,
            "user_id": identity.user_id,
            "dataset": (state.intent or {}).get("dataset_id") or "unresolved",
            "generated_at": self.now(),
        }
        if state.status == "waiting_approval":
            if _review_id(state):
                review = self.store.get_review(_review_id(state), tenant_id=state.tenant_id, purpose=state.purpose)
                if review.state == "pending":
                    outcome = AnalyticsReviewOutcome(
                        **base,
                        review_id=review.review_id,
                        plan_fingerprint=review.plan_fingerprint,
                        risk_reasons=[(state.approval_state or {}).get("reason") or "human_approval"],
                        expires_at=review.expires_at,
                        allowed_actions=["approve", "reject"],
                    )
                    return AnalyzeRunResponse(run_id=state.run_id, state="waiting_review", outcome=outcome)
                return AnalyzeRunResponse(run_id=state.run_id, state="running")  # decided, resume pending
            clarification = AnalyticsClarificationState.model_validate(state.clarification_state or {})
            outcome = AnalyticsClarifyOutcome(
                **base,
                questions=[
                    AnalyticsClarificationQuestion(
                        id=item.code,
                        prompt=item.prompt,
                        choices=[AnalyticsClarificationChoice(id=c, label=_choice_label(item.code, c)) for c in item.candidate_ids[:8]],
                        free_text_allowed=False,
                    )
                    for item in clarification.ambiguities
                    if item.code not in clarification.selected_choices
                ]
                or [AnalyticsClarificationQuestion(id="confirm", prompt="Confirm the selection.")],
            )
            return AnalyzeRunResponse(run_id=state.run_id, state="waiting_clarification", outcome=outcome)
        if state.status != "terminal" or state.terminal_outcome is None:
            return AnalyzeRunResponse(run_id=state.run_id, state="running")
        if self.sealer is not None:
            self.sealer.seal(state)  # idempotent; feedback binds to this sealed evidence
        outcome = self._terminal(state, base)
        self._count_coverage_refusal(identity, state)
        if isinstance(outcome, AnalyticsRefuseOutcome) and self.standard is not None:
            record = self.standard.answer(state) if make_standard and _is_requester(identity, state) else self.standard.lookup(state.tenant_id, state.run_id)
            outcome = _standard(base, outcome, record) if record is not None else outcome
        if isinstance(outcome, AnalyticsAnswerOutcome) and not _is_requester(identity, state):
            # The rows were computed under the requester's identity and policy values; nobody else receives them (F-05).
            outcome = AnalyticsRefuseOutcome(
                **base,
                reason_code="unauthorized",
                explanation="Only the person who asked can see this answer's rows.",
            )
        return AnalyzeRunResponse(run_id=state.run_id, state="terminal", outcome=outcome)

    def _count_coverage_refusal(self, identity: AnalyticsIdentity, state: AgentRunState) -> None:
        if self.refusal_recorder is None or state.terminal_outcome is None or state.terminal_outcome.kind != "failed":
            return
        reference = next((e.message_reference for e in state.errors if e.code == "intent_coverage_mismatch"), None)
        if reference:
            try:
                self.refusal_recorder(run_id=state.run_id, tenant_id=identity.tenant_id, code="intent_coverage_mismatch",
                                      question=state.request_text, reference=reference)
            except Exception:  # noqa: BLE001 - a backlog failure must never change an answer or a refusal
                pass

    def _terminal(self, state: AgentRunState, base: dict[str, Any]):
        kind = state.terminal_outcome.kind
        codes = [error.code for error in state.errors]
        if kind == "succeeded":
            try:
                material = self.answers.answer_for(state)
            except (
                LookupError
            ):  # a restart or restore leaves the evidence but not the rows: say so, do not fail the request
                material = None
            if material is None:
                return AnalyticsFailedOutcome(
                    **base,
                    error_code="internal_error",
                    message="The answer is unavailable.",
                    retryable=True,
                    retry_guidance="resubmit_with_new_idempotency_key",
                )
            return _answer(base, state, material)
        if kind == "failed" and "intent_coverage_mismatch" in codes:
            from app.runtime.intent_coverage import explain_coverage, words_from_reference

            reference = next(e.message_reference for e in state.errors if e.code == "intent_coverage_mismatch")
            return AnalyticsRefuseOutcome(
                **base,
                reason_code="unsupported_request",
                explanation=explain_coverage(words_from_reference(state.request_text, reference)),
                remediation="Remove the extra conditions, or ask the data owner to add them as certified concepts.",
            )
        if kind == "failed" and "intent_echo_mismatch" in codes:
            from app.runtime.intent_echo import explain

            reference = next(e.message_reference for e in state.errors if e.code == "intent_echo_mismatch")
            return AnalyticsRefuseOutcome(
                **base,
                reason_code="unsupported_request",
                explanation=explain(reference.split(";")),
                remediation="Rephrase the question using certified metrics and dimensions, or ask the data owner to add the concept.",
            )
        if (
            kind == "failed" and "unsupported_request" in codes
        ):  # the run's kind stays "failed"; the caller is told it is a refusal
            return AnalyticsRefuseOutcome(
                **base,
                reason_code="unsupported_request",
                explanation="This question is not one the certified analytics can answer.",
                remediation="Ask about a certified metric or dimension, or contact the data owner.",
            )
        refs = [error.message_reference for error in state.errors]
        if any(r.endswith("ontology:value_not_found") for r in refs):
            return AnalyticsRefuseOutcome(
                **base,
                reason_code="unsupported_request",
                explanation="A value in the question is not one of the known values for that field, so nothing was answered. A zero here would have meant \"no such value\", not \"none\".",
                remediation="Check the spelling of the value, or ask the data owner for the list of known values.",
            )
        if any(":time_granularity_missing" in r for r in refs):
            # WP-F1 P07: the reading grouped by a date without saying by which period (or gave a period to a field that is not a date). A refusal the
            # person can act on, never "the run failed".
            return AnalyticsRefuseOutcome(
                **base,
                reason_code="unsupported_request",
                explanation="The question groups by a date without saying by which period (day, week, month, quarter or year), so nothing was answered.",
                remediation="Ask again naming the period, for example \"number of orders by week\".",
            )
        if any(":restricted_field" in r for r in refs):
            return AnalyticsRefuseOutcome(
                **base,
                reason_code="policy_restricted",
                explanation="The question asks to filter or group by a field the certified definitions mark as restricted.",
                remediation="Ask for a total, or a breakdown by an allowed dimension.",
            )
        if any(":ratio_unsupported" in r for r in refs):
            return AnalyticsRefuseOutcome(
                **base,
                reason_code="unsupported_request",
                explanation="This ratio needs a calculation the analytics cannot do yet (its two sides need different conditions).",
                remediation="Ask for the two numbers separately, or ask the data owner to add a ratio over the same conditions.",
            )
        if any(e.code == "compile_failed" and e.message_reference.endswith(":unsafe_join") for e in state.errors):
            # WP-E7: the compiler refused a join (no approved path, or a history join with no profiled evidence). A refusal, never "the run failed".
            return AnalyticsRefuseOutcome(
                **base,
                reason_code="unsupported_request",
                explanation="This question needs tables joined in a way the certified definitions do not support yet (no approved join, or a "
                "history join whose versions have not been checked against the data), so nothing was answered.",
                remediation="Ask the data owner to approve and profile the join, or ask without the field that needs it.",
            )
        if kind == "refused":
            return _refusal(base, [error.message_reference for error in state.errors if error.code == "policy_denied"])
        if kind == "review_required":
            return AnalyticsRefuseOutcome(
                **base,
                reason_code="stale_metadata",
                explanation="The request could not proceed against current certified context or review.",
                remediation="Resubmit the request.",
            )
        code, message, retryable = _failure(codes, kind)
        return AnalyticsFailedOutcome(
            **base,
            error_code=code,
            message=message,
            retryable=retryable,
            retry_guidance="resubmit_with_new_idempotency_key" if retryable else None,
        )


def _refusal(base: dict[str, Any], references: list[str]) -> AnalyticsRefuseOutcome:
    """Say why in terms a person can act on, without naming policy values, counts, or which records were involved."""
    if any(reference.endswith("cohort_too_small") for reference in references):
        return AnalyticsRefuseOutcome(
            **base,
            reason_code="policy_restricted",
            explanation="Some groups in this breakdown are too small to report, so the result is withheld to protect privacy.",
            remediation="Ask for a broader grouping (for example by month instead of by day) or a wider time range.",
        )
    if any(reference.endswith("purpose_not_authorized") for reference in references):
        return AnalyticsRefuseOutcome(
            **base,
            reason_code="unauthorized",
            explanation="Your account is not authorized to ask questions for this purpose.",
            remediation="Ask your administrator for access, or check the purpose you selected.",
        )
    return AnalyticsRefuseOutcome(
        **base,
        reason_code="policy_restricted",
        explanation="This request is restricted by policy or was not approved in review.",
        remediation="Contact the data owner or a reviewer if you believe you should have access.",
    )


def _rows_capped_at(intent: dict[str, Any] | None, result: Any) -> int | None:
    """The row limit, when a grouped answer (or an analysis) has exactly that many rows: more groups may exist and the person must be told (the result
    check's `limit_reached` warning, which only the evidence record and agents saw before). None otherwise. It adds a field only; the rows are unchanged."""
    intent = intent or {}
    limit = int(intent.get("limit") or 100)
    if getattr(result, "truncated", False) or getattr(result, "row_count", 0) != limit:
        return None
    return limit if intent.get("group_by") or intent.get("analysis") else None


def _empty_match_note(intent: dict[str, Any] | None, result: Any) -> list[str]:
    """A bare 0 (or an empty total) after a filter can mean "nothing matched" as easily as "the count is zero". Say which conditions were applied, so a person reads it as the former.
    It adds a note only; the number, the claims and the evidence are unchanged."""
    intent = intent or {}
    rows = list(getattr(result, "rows", []) or [])
    if len(rows) != 1 or len(rows[0]) != 1:
        return []
    cell = rows[0][0]
    try:
        if cell is not None and float(cell) != 0.0:
            return []
    except (TypeError, ValueError):
        return []
    parts = [f"{f['field_id'].split('.')[-1].replace('_', ' ')} {str(f['operator']).replace('_', ' ')} {', '.join(str(v)[:40] for v in f['values'])}" for f in intent.get("filters") or []]
    if intent.get("time_range"):
        parts.append("a time period")
    if not parts:
        return []
    return [f"The result is zero or empty with these conditions applied: {'; '.join(parts)}. That can mean no row matched them, not only that the count is zero."]


def built_in_limits(contracts: Any, intent: dict[str, Any] | None) -> tuple[dict[str, Any], ...]:
    """The limits each asked-for metric always carries, from its certified contract (`required_filter_ids`), as the evidence lists them. A person cannot see these in
    their question, so the answer states them. Empty when the contract is not found: the screen then simply shows less, never something invented."""
    ref = (intent or {}).get("semantic_contract") or {}
    try:
        contract = contracts.get_certified(ref["contract_id"], ref["contract_version"]).contract
    except (KeyError, LookupError, AttributeError):
        return ()
    filters = {f.id: f for f in contract.filters}
    wanted = {m["metric_id"] for m in (intent or {}).get("metrics", [])}
    rows: list[dict[str, Any]] = []
    for metric in contract.metrics:
        for filter_id in metric.required_filter_ids if metric.id in wanted else []:
            f = filters.get(filter_id)
            if f is None:
                continue
            literal = f.literal_value if f.value_source == "literal" else None
            for value in (literal if isinstance(literal, list) else [literal]):  # one row per value of an in / not_in list, like the applied filters
                row = {"field_id": f.field_id, "operator": str(f.operator), "value": value}
                if row not in rows:
                    rows.append(row)
    return tuple(rows)


def metric_units(contracts: Any, intent: dict[str, Any] | None) -> tuple[dict[str, Any], ...]:
    """The unit each asked-for metric states in its certified contract, as `{metric_id, kind, code?, label?}`. A metric that states none is left out, so the screen shows a bare
    number rather than a unit nobody certified. Empty when the contract is not found."""
    ref = (intent or {}).get("semantic_contract") or {}
    try:
        contract = contracts.get_certified(ref["contract_id"], ref["contract_version"]).contract
    except (KeyError, LookupError, AttributeError):
        return ()
    units = {m.id: m.unit for m in contract.metrics if getattr(m, "unit", None) is not None}
    return tuple({"metric_id": m["metric_id"], **units[m["metric_id"]].model_dump(mode="json")} for m in (intent or {}).get("metrics", []) if m["metric_id"] in units)


def analysis_evidence(contracts: Any, intent: dict[str, Any] | None) -> tuple[str, str] | None:
    """The analysis operator in plain words, and what its result check established, for the answer's evidence. None without an operator. A
    missing contract gives None too: the evidence then shows less, never a description worked out from anything but the certified contract."""
    if not (intent or {}).get("analysis"):
        return None
    from app.execution.analysis_checks import OPERATOR_CHECKS, check_name
    from app.runtime.analysis_words import describe_analysis
    from packages.platform_contracts.analytics_intent import AnalyticalIntent

    ref = (intent or {}).get("semantic_contract") or {}
    try:
        contract = contracts.get_certified(ref["contract_id"], ref["contract_version"]).contract
        parsed = AnalyticalIntent.model_validate(intent)
    except (KeyError, LookupError, AttributeError, ValueError):
        return None
    words = describe_analysis(parsed, contract)
    return (words, OPERATOR_CHECKS[check_name(parsed, contract)][:500]) if words else None


def applied_joins(plans: Any, state: AgentRunState) -> tuple[str, ...]:
    """The ids of the certified joins in the run's compiled plan, as the compiler recorded them. Empty when the plan is not found: the evidence then
    shows less, never something worked out again."""
    try:
        plan = plans.get(state.tenant_id, state.run_id, state.compiled_plan_reference)
    except LookupError:
        return ()
    return tuple(getattr(plan, "applied_join_ids", ()))


def _applied_filters(intent: dict[str, Any] | None) -> list[dict[str, Any]]:
    """The conditions the validated intent applied, as the evidence lists them: each filter (one row per value of an in / not_in list) and the time period as
    a from and a to bound on its dimension. Only what the question itself asked for: a metric's own built-in limits live in the contract, which is not read here."""
    intent = intent or {}
    rows: list[dict[str, Any]] = []
    for item in intent.get("filters") or []:
        for value in item.get("values") or [None]:
            rows.append({"field_id": item["field_id"], "operator": str(item["operator"]), "value": value})
    period = intent.get("time_range")
    if period:
        dimension = period["dimension_id"]
        if period.get("start"):
            rows.append({"field_id": dimension, "operator": "greater_than_or_equal", "value": str(period["start"])})
        if period.get("end"):
            rows.append({"field_id": dimension, "operator": "less_than_or_equal" if period.get("inclusive_end", True) else "less_than", "value": str(period["end"])})
    return rows


def _suppressed_note(result: Any) -> list[str]:
    """The stated reason for groups left out under policy P1 (`app/compiler/restricted_keys.py`): how many, never their counts."""
    from app.compiler.restricted_keys import SUPPRESSED_REASON

    dropped = getattr(result, "suppressed_groups", 0)
    if not dropped:
        return []
    return [f"{dropped} group{'s are' if dropped != 1 else ' is'} not shown: {SUPPRESSED_REASON}."]


def _answer(base: dict[str, Any], state: AgentRunState, material: AnswerMaterial) -> AnalyticsAnswerOutcome:
    explanation, result = material.explanation, material.result
    viz = explanation.visualization
    answer = (
        " ".join(claim.text for claim in explanation.claims) or "The validated result is returned without narrative."
    )
    contract = ((state.intent or {}).get("semantic_contract") or {}).get("contract_version")
    return AnalyticsAnswerOutcome(
        **{**base, "assumptions": [*base.get("assumptions", []), *_empty_match_note(state.intent, result), *_suppressed_note(result)]},
        answer=answer,
        explanation_status=explanation.status,
        claims=[AnalyticsClaim(text=c.text, cites=list(c.cites)) for c in explanation.claims],
        result=AnalyticsResultTable(
            columns=list(result.columns),
            rows=[[_canonical(v) for v in row] for row in result.rows],
            row_count=result.row_count,
        ),
        visualization=AnalyticsVisualization(
            kind=viz.kind,
            x_column=viz.x.column_index if viz.x else None,
            y_columns=[b.column_index for b in viz.y],
            semantic_ids=[b.semantic_id for b in ([viz.x] if viz.x else []) + list(viz.y)],
            row_limit=viz.row_limit,
        ),
        evidence={
            "semantic_contract_version": contract,
            "metric_ids": [m["metric_id"] for m in (state.intent or {}).get("metrics", [])],
            "dimension_ids": [g["dimension_id"] for g in (state.intent or {}).get("group_by", [])],
            "filters": _applied_filters(state.intent),
            "limits": list(material.limits),
            "units": list(material.units),
            "join_ids": list(material.joins),
            **({"analysis": material.analysis[0], "analysis_check": material.analysis[1]} if material.analysis else {}),
            **({"rows_capped_at": capped} if (capped := _rows_capped_at(state.intent, result)) else {}),
            "result_fingerprint": explanation.result_fingerprint,
        },
    )


_STANDARD_NOTE = "Standard answer: the model wrote this query and no certified definition covers the question. Check the query before relying on the number."


def _standard(base: dict[str, Any], refusal: AnalyticsRefuseOutcome, record: Any):
    """A standard answer in place of a coverage refusal, labelled not certified; or the refusal with a note saying a standard answer was tried and why it is not shown."""
    if record.status != "answered" or record.result is None:
        tried = f"A standard answer was tried and is not shown: {record.reason}." if record.reason else "A standard answer was tried and is not shown."
        return refusal.model_copy(update={"assumptions": [*refusal.assumptions, tried]})
    result = record.result
    rows = [[_canonical(v) for v in row] for row in result.rows[:1_000]]
    single = len(rows) == 1 and len(result.columns) == 1
    if single:
        from app.runtime.template_explainer import _grouped

        answer = f"The result is {_grouped(str(rows[0][0]))}." if rows[0][0] is not None else "The result is empty."
    else:
        answer = f"The query returned {len(rows)} row{'s' if len(rows) != 1 else ''}." + (" Only the first rows are shown." if result.truncated else "")
    return AnalyticsAnswerOutcome(
        **{**base, "assumptions": [_STANDARD_NOTE, *_corrections(record)]},
        certified=False,
        answer=answer,
        explanation_status="evidence_only",
        result=AnalyticsResultTable(columns=list(result.columns), rows=rows, row_count=len(rows)),
        visualization=AnalyticsVisualization(kind="stat" if single else "table", row_limit=max(1, len(rows))),
        evidence={"generated_sql": record.sql, "attempts": list(record.attempts), "reading": record.reading, "model_version": record.model_version, "prompt_version": record.prompt_version},
    )


def _corrections(record: Any) -> list[str]:
    """For an answer that took more than one query: why each earlier one was not used."""
    return [f"Attempt {n} was not used: {a['reason']}." for n, a in enumerate(record.attempts[:-1], 1)]


def _failure(codes: list[str], kind: str) -> tuple[str, str, bool]:
    if "run_deadline_exceeded" in codes:
        return "query_timeout", "The request exceeded its time budget.", True
    if any(
        code.startswith(("execution", "execute", "control_query", "fake_execution", "estimate_failed"))
        for code in codes
    ):
        return "executor_unavailable", "Query execution failed.", True
    if MODEL_SPEND_EXHAUSTED in codes:
        return "planner_unavailable", "Your workspace has used its model allowance for now, so the question was not read. Please try again later.", True
    if "malformed_model_output" in codes:
        return "planner_unavailable", "The request could not be planned.", True
    if kind == "cancelled":
        return "internal_error", "The run was cancelled.", False
    return "internal_error", "The run failed.", False


def _review_id(state: AgentRunState) -> str | None:
    approval = state.approval_state if isinstance(state.approval_state, dict) else {}
    return approval.get("review_id")


def _tag(identity: AnalyticsIdentity) -> str:
    return hashlib.sha256(identity.user_id.encode()).hexdigest()[:16]


def requester_tag(identity: AnalyticsIdentity) -> str:
    """The requester's tag: a hash of the user id, used in request ids and as the person key for usage limits."""
    return _tag(identity)


def request_id_for(identity: AnalyticsIdentity, idempotency_key: str) -> str:
    """The request ID the service gives a request; it carries the requester's tag, which decides who may read the run."""
    return f"{_tag(identity)}:{idempotency_key}"


def _is_requester(identity: AnalyticsIdentity, state: AgentRunState) -> bool:
    return state.request_id.split(":", 1)[0] == _tag(identity)


def _owner() -> str:
    """A random worker id and lease token (a timestamp hash could collide between two requests in the same microsecond)."""
    return f"api-{secrets.token_hex(12)}"
