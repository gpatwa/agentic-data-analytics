"""`/api/v2/analytics` governed endpoints (ADS-045).

The router is mounted but inert until a runtime is configured: with no `GovernedAnalyzeService`
or OIDC verifier every call returns 503, so nothing activates a production path by implication.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field

from app.runtime.analyze_service import GovernedAnalyzeService, ServiceError
from app.runtime.feedback_service import FeedbackService
from app.security import AuthenticationError, IdentityResolver, OIDCVerifier, caller_kind
from packages.platform_contracts.analytics_v2_api import (
    AnalyzeRequest,
    AnalyzeRunResponse,
    ClarifyRequest,
    ReviewDecisionRequest,
)
from packages.platform_contracts.feedback import FeedbackReceipt, FeedbackSubmission
from packages.platform_contracts.security import AnalyticsIdentity


class RecipeRequest(BaseModel):
    purpose: str = Field(min_length=1, max_length=255)
    run_id: str = Field(min_length=1, max_length=255)  # the answered question the comparison starts from


class FixQueryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    purpose: str = Field(min_length=1, max_length=255)
    question: str = Field(min_length=3, max_length=2_000)  # what the query is meant to answer
    sql: str = Field(min_length=1, max_length=10_000)


class ListAnswerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    purpose: str = Field(min_length=1, max_length=255)
    question: str = Field(min_length=3, max_length=2_000)


class CertifyNames(BaseModel):
    metric_id: str | None = Field(default=None, min_length=2, max_length=63)
    display_name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str = Field(default="", max_length=1_000)
    unit: dict[str, str] | None = None  # {"kind": "currency", "code": "GBP"} or {"kind": "count", "label": "lines"}
    synonyms: list[str] = Field(default_factory=list, max_length=20)  # certified words people use for the new metric


class CertifyRequest(CertifyNames):
    metric_id: str = Field(min_length=2, max_length=63)
    display_name: str = Field(min_length=1, max_length=255)
    fingerprint: str = Field(min_length=64, max_length=64)  # from the preview: the certifier approves exactly the draft they saw


@dataclass
class V2Runtime:
    service: GovernedAnalyzeService | None = None
    verifier: OIDCVerifier | None = None
    feedback: FeedbackService | None = None
    resolver: IdentityResolver | None = None  # when set, it replaces the bare verifier (groups, delegation)
    briefs: Any = None  # a ReviewBriefService; reviewers and the review assistant read briefs through it
    recipes: Any = None  # a RecipeService (app.runtime.recipes); None leaves the recipe endpoints answering 503
    certify: Any = None  # a CertifyService (app.runtime.certify_answer); None leaves "Verify and certify" answering 503
    warm: Any = None  # a WarmUpService (app.connect.warmup_service) when Connect on Databricks is enabled; None otherwise



def _http_error(exc: Any) -> HTTPException:
    """The HTTP error for a service refusal (anything with `status` and `code`): the stable code, plus plain words and Retry-After where
    the service gives them (a usage limit)."""
    detail, retry = getattr(exc, "detail", None), getattr(exc, "retry_after_seconds", None)
    if detail is None:
        return HTTPException(exc.status, exc.code)
    headers = {"Retry-After": str(retry)} if retry else None
    return HTTPException(exc.status, {"code": exc.code, "detail": detail}, headers=headers)

def build_v2_router(runtime: V2Runtime, api_key_dependency) -> APIRouter:
    router = APIRouter(prefix="/api/v2/analytics", tags=["analytics-v2"], dependencies=[Depends(api_key_dependency)])

    def identity(authorization: str | None = Header(default=None)) -> AnalyticsIdentity:
        if runtime.service is None or runtime.verifier is None:
            raise HTTPException(503, "governed_runtime_not_configured")
        scheme, _, token = (authorization or "").partition(" ")
        if scheme.lower() != "bearer" or not token:
            raise HTTPException(401, "missing_bearer_token", headers={"WWW-Authenticate": "Bearer"})
        try:
            return runtime.resolver.resolve(token) if runtime.resolver else runtime.verifier.verify(token)
        except AuthenticationError as exc:
            raise HTTPException(401, "invalid_identity_token", headers={"WWW-Authenticate": "Bearer"}) from exc

    def respond(call, response: Response) -> AnalyzeRunResponse:
        try:
            result = call()
        except ServiceError as exc:
            raise _http_error(exc) from exc
        response.status_code = 202 if result.state == "running" else 200
        return result

    @router.post("/warm", status_code=202)
    def warm(response: Response, who: AnalyticsIdentity = Depends(identity)) -> dict[str, str]:
        """Warm this tenant's connected warehouse because a user is opening the workspace. Answers at once with a code and never waits for the warehouse; a tenant with no
        connection, or whose connection has warming off, gets `skipped_disabled` (no information about other tenants is possible: the tenant comes from the identity)."""
        code = runtime.warm.request(who.tenant_id) if runtime.warm is not None else "skipped_disabled"
        response.status_code = 202 if code == "warming" else 200
        return {"code": code}

    @router.post("/analyze", response_model=AnalyzeRunResponse)
    def analyze(
        body: AnalyzeRequest,
        response: Response,
        who: AnalyticsIdentity = Depends(identity),
        idempotency_key: str | None = Header(default=None),
    ):
        if runtime.warm is not None:
            runtime.warm.on_question(who.tenant_id)  # fallback for clients that never call /warm; never raises, never waits
        return respond(
            lambda: runtime.service.analyze(
                who, purpose=body.purpose, idempotency_key=idempotency_key or "", request_text=body.request_text
            ),
            response,
        )

    def recipe(call):
        from app.runtime.recipes import RecipeError

        if runtime.recipes is None:
            raise HTTPException(503, "recipes_not_configured")
        try:
            return call(runtime.recipes)
        except RecipeError as exc:
            raise HTTPException(exc.status, {"code": exc.code, "detail": exc.detail}) from exc

    @router.post("/recipes/compare-periods/plan")
    def compare_periods_plan(body: RecipeRequest, who: AnalyticsIdentity = Depends(identity)):
        """What the comparison would cover, for the person to confirm. Runs nothing."""
        return recipe(lambda r: r.plan(who, purpose=body.purpose, base_run_id=body.run_id))

    @router.post("/recipes/compare-periods")
    def compare_periods(body: RecipeRequest, who: AnalyticsIdentity = Depends(identity), idempotency_key: str | None = Header(default=None)):
        """Compare an answered question's metric with the period just before it, and say where the change is concentrated. Every step is an ordinary governed run."""
        return recipe(lambda r: r.compare_periods(who, purpose=body.purpose, idempotency_key=idempotency_key or "", base_run_id=body.run_id))

    def certifying(call):
        from app.runtime.certify_answer import CertifyError

        if runtime.certify is None:
            raise HTTPException(503, "certify_not_configured")
        try:
            return call(runtime.certify)
        except CertifyError as exc:
            raise HTTPException(exc.status, {"code": exc.code, "detail": exc.detail}) from exc

    def names(body: CertifyNames):
        from app.runtime.certify_answer import Names

        if body.metric_id is None or body.display_name is None:
            return None
        return Names(metric_id=body.metric_id, display_name=body.display_name, description=body.description, unit=body.unit, synonyms=tuple(body.synonyms))

    @router.post("/standard-answers/fix-query")
    def fix_query(body: FixQueryRequest, who: AnalyticsIdentity = Depends(identity)):
        """Run the caller's own read-only SQL, or a model's correction of it. Not certified; 403 where standard answers are off."""
        try:
            return runtime.service.fix_query(who, purpose=body.purpose, question=body.question, sql=body.sql)
        except ServiceError as exc:
            raise _http_error(exc) from exc

    @router.post("/standard-answers/list")
    def list_answer(body: ListAnswerRequest, who: AnalyticsIdentity = Depends(identity)):
        """A list of people or accounts with their identifiers (WP-G3): allowed roles only, audited, not certified; 403 unless the tenant turned it on."""
        from app.runtime.list_answers import answer_list

        try:
            return answer_list(runtime.service.standard, who, purpose=body.purpose, question=body.question)
        except ServiceError as exc:
            raise _http_error(exc) from exc

    @router.get("/standard-answers/worth-certifying")
    def worth_certifying(who: AnalyticsIdentity = Depends(identity)):
        """Read-only, certifiers only: standard answers grouped by query, most asked first, and whether each could become a certified definition."""
        return certifying(lambda c: {"candidates": c.worth_certifying(who)})

    @router.post("/runs/{run_id}/certify/preview")
    def certify_preview(run_id: str, body: CertifyNames, who: AnalyticsIdentity = Depends(identity)):
        """Certifiers only, never agents: the contract draft a standard answer would become, the checks, and a fingerprint. Writes nothing."""
        return certifying(lambda c: c.preview(who, run_id, names(body)))

    @router.post("/runs/{run_id}/certify")
    def certify(run_id: str, body: CertifyRequest, who: AnalyticsIdentity = Depends(identity)):
        """Certifiers only, never agents, never the asker (except in a one-person workspace): the previewed draft becomes a new certified version."""
        return certifying(lambda c: c.certify(who, run_id, names(body), body.fingerprint))

    @router.get("/runs/{run_id}", response_model=AnalyzeRunResponse)
    def status(run_id: str, purpose: str, response: Response, who: AnalyticsIdentity = Depends(identity)):
        return respond(lambda: runtime.service.status(who, purpose=purpose, run_id=run_id), response)

    @router.post("/runs/{run_id}/clarify", response_model=AnalyzeRunResponse)
    def clarify(run_id: str, body: ClarifyRequest, response: Response, who: AnalyticsIdentity = Depends(identity)):
        return respond(
            lambda: runtime.service.clarify(
                who,
                purpose=body.purpose,
                run_id=run_id,
                ambiguity_code=body.ambiguity_code,
                selected_id=body.selected_id,
            ),
            response,
        )

    @router.post("/runs/{run_id}/review", response_model=AnalyzeRunResponse)
    def review(
        run_id: str, body: ReviewDecisionRequest, response: Response, who: AnalyticsIdentity = Depends(identity)
    ):
        if caller_kind(who) != "human":  # agents and delegated callers can never decide a review
            raise HTTPException(403, "human_required")
        return respond(
            lambda: runtime.service.decide_review(
                who,
                purpose=body.purpose,
                run_id=run_id,
                decision=body.decision,
                plan_fingerprint=body.plan_fingerprint,
                note=body.note,
            ),
            response,
        )

    @router.get("/reviews/pending")
    def pending_reviews(purpose: str, who: AnalyticsIdentity = Depends(identity)):
        """Read-only: reviews waiting for a decision, for a reviewer or the review assistant."""
        if runtime.briefs is None:
            raise HTTPException(503, "review_brief_not_configured")
        from app.decision_support.brief import BriefError

        try:
            return {"reviews": runtime.briefs.pending(who, purpose=purpose)}
        except BriefError as exc:
            raise _http_error(exc) from exc

    @router.get("/runs/{run_id}/review-brief")
    def review_brief(run_id: str, purpose: str, who: AnalyticsIdentity = Depends(identity)):
        """Read-only: the facts of a paused review for a reviewer or the review assistant. It decides nothing."""
        if runtime.briefs is None:
            raise HTTPException(503, "review_brief_not_configured")
        from app.decision_support.brief import BriefError

        try:
            return runtime.briefs.brief(who, purpose=purpose, run_id=run_id)
        except BriefError as exc:
            raise _http_error(exc) from exc

    @router.post("/runs/{run_id}/feedback", response_model=FeedbackReceipt, status_code=201)
    def feedback(
        run_id: str,
        body: FeedbackSubmission,
        response: Response,
        who: AnalyticsIdentity = Depends(identity),
        idempotency_key: str | None = Header(default=None),
    ):
        if runtime.feedback is None:
            raise HTTPException(503, "feedback_not_configured")
        try:
            receipt, _ = runtime.feedback.submit(
                who, run_id=run_id, idempotency_key=idempotency_key or "", submission=body
            )
        except ServiceError as exc:
            raise _http_error(exc) from exc
        response.status_code = 201 if receipt.created else 200
        return receipt

    return router
