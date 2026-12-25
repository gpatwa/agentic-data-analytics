"""Production wiring of the governed v2 runtime for the pilot (one API replica).

Builds every node of graph-v2 with real providers: PostgreSQL control store and evidence chain, a read-only PostgreSQL warehouse
gateway, the certified compiler, in-process context from the certified registry, an OpenAI-compatible model behind a bounded retry
and circuit breaker, a deterministic grounded explainer, and the Entra ID verifier. `build_pilot_runtime(settings)` returns a
`V2Runtime` for `app.main`; the same class is used by the tests with injected fakes.

Pilot constraints (documented in infra/terraform/azure-analytics-pilot/README.md): one replica (quota state and the answer-row handoff are
process-local), no OpenSearch, and no prompt rollout pointer in the runtime.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from sqlalchemy import create_engine

from app.api_v2 import V2Runtime
from app.compiler import PostgreSQLCompilerAdapter
from app.compiler.service import CertifiedIntentCompiler
from app.context.registry_context import (
    CertifiedContracts,
    FixedOntology,
    FixedSnapshots,
    SnapshotSearch,
    certified_vocabulary,
    context_from_contract,
)
from app.decision_support import ReviewBriefService
from app.execution import (
    ExecutionLimits,
    ExecutionResultStore,
    GatewayCostEstimator,
    GatewayExecutor,
    PostgresGateway,
    run_control_totals,
)
from app.resilience.retry import CircuitBreaker, ResilientGateway, ResilientModelClient
from app.runtime import (
    AgentGraphRunner,
    BootstrapRequest,
    ControlStore,
    EvidenceSealer,
    ExplanationStore,
    ValidationReportStore,
    certified_intent_node,
    clarification_node,
    compile_node,
    context_retrieval_node,
    estimate_node,
    explain_node,
    fake_execution_node,
    governed_graph_v2,
    identity_bootstrap_node,
    ontology_resolution_node,
    policy_node,
    result_validation_node,
    review_decision_node,
    structured_intent_node,
)
from app.runtime.analyze_service import (
    AnswerMaterial,
    GovernedAnalyzeService,
    analysis_evidence,
    applied_joins,
    built_in_limits,
    metric_units,
)
from app.runtime.evidence_store import EvidenceStore
from app.runtime.feedback_service import FeedbackService
from app.runtime.feedback_store import FeedbackStore
from app.runtime.governed_stages import CompiledPlanStore, PolicyValueStore, analytics_plan_node
from app.runtime.run_start import SnapshotSelectionError, new_governed_run_state
from app.runtime.template_explainer import template_explainer
from app.runtime.usage_limits import UsageLimiter, limiter_from_settings, metered
from app.runtime.usage_store import SqlUsageStore
from app.semantic_registry import SemanticRegistry
from packages.platform_contracts.agent_runtime import NodeOutput, RunBudget
from packages.platform_contracts.security import AnalyticsIdentity

DEFAULT_ROLE_MAP = {
    "Analytics.Analyst": (["analytics"], ["analyst"]),
    "Analytics.Reviewer": ([], ["analytics-reviewer"]),
    "Analytics.ReviewAssistant": ([], ["analytics-review-assistant"]),
}


@dataclass(frozen=True)
class TenantAssets:
    """Everything one tenant's governed run needs that is not shared: its own warehouse gateway, a compiler for that warehouse's
    dialect, the certified contracts for its tables and the context and vocabulary built from them."""

    gateway: Any
    compiler: Any
    contracts: Any
    context: Any
    ontology: Any
    vocabulary: str | None = None


@dataclass
class GovernedRuntime:
    control: ControlStore
    evidence: EvidenceStore
    gateway: Any  # an execution gateway with `dialect`, `estimate`, `execute`
    compiler: Any
    contracts: CertifiedContracts
    contexts: Mapping[str, tuple[Any, Any]]  # analytics tenant -> (context snapshot, ontology snapshot)
    model_factory: Callable[[str], Any]  # request id -> a structured-output client
    explainer: Callable = template_explainer
    review_threshold: float = 5_000.0
    max_cost_units: float = 10_000.0  # the run budget: an estimate above it fails the run before any statement executes
    execution_max_cost_units: float = 1_000_000.0  # the gateway's own limit on a statement's estimated cost, a second bound beneath the run budget
    run_seconds: int = 120
    min_cohort: int | None = None
    run_id_key: bytes | None = None
    require_run_id_key: bool = False
    plans: CompiledPlanStore = None  # type: ignore[assignment]
    results: ExecutionResultStore = None  # type: ignore[assignment]
    policy_values: PolicyValueStore = None  # type: ignore[assignment]
    explanations: ExplanationStore = field(default_factory=ExplanationStore)
    reports: ValidationReportStore = field(default_factory=ValidationReportStore)
    model_breaker: CircuitBreaker = field(default_factory=lambda: CircuitBreaker("model"))
    warehouse_breaker: CircuitBreaker = field(default_factory=lambda: CircuitBreaker("warehouse"))
    vocabularies: Mapping[str, str] = field(default_factory=dict)  # tenant -> certified ids shown to the model
    # tenant -> that tenant's own connected warehouse gateway, or None to use `gateway` (the pilot's). Raising fails the run closed: a
    # tenant with a connection never falls back to another warehouse.
    gateway_for_tenant: Callable[[str], Any | None] | None = None
    # tenant -> all of that tenant's own assets (`app.connect.tenant_assets`), or None for the pilot's. Raising fails the run closed.
    assets_for_tenant: Callable[[str], TenantAssets | None] | None = None
    # tenants whose questions must be fully covered by the interpreted request (`app.runtime.intent_coverage`); "*" is all; empty is off
    coverage_tenants: frozenset[str] = frozenset()
    confirm_tenants: frozenset[str] = frozenset()  # S6: ask the requester to confirm instead of refusing on a wording mismatch; off unless listed
    refusal_recorder: Any = None  # optional E3 hook: counts coverage refusals by salted word hash; set by a deployment that opts in
    # rate and spend limits for every question that calls the model (pilot bar, `standard_path_pilot_bar`); None means none (tests). The
    # deployed wiring always sets one. A standard service without its own limiter shares this one.
    usage: UsageLimiter | None = None
    standard: Any = None  # a StandardAnswerService (app.runtime.standard_answers); None (the deployed default until the security review) means no standard answers
    _tenant_breakers: dict[str, CircuitBreaker] = field(default_factory=dict)

    def __post_init__(self) -> None:
        engine = self.control.engine
        self.plans = self.plans or CompiledPlanStore(engine)
        self.results = self.results or ExecutionResultStore(engine)
        self.policy_values = self.policy_values or PolicyValueStore(engine)
        if self.usage is not None and self.standard is not None and getattr(self.standard, "usage", None) is None:
            self.standard.usage = self.usage

    # ---- graph ----

    def _context(self, tenant_id: str):
        try:
            return self.contexts[tenant_id]
        except KeyError as exc:
            raise SnapshotSelectionError("snapshot_tenant_mismatch") from exc

    def _tenant(self, tenant_id: str) -> SimpleNamespace:
        """The gateway, breaker, compiler, contracts, context, ontology and vocabulary this tenant's run uses."""
        assets = self.assets_for_tenant(tenant_id) if self.assets_for_tenant else None
        if assets is not None:
            breaker = self._tenant_breakers.setdefault(tenant_id, CircuitBreaker(f"warehouse:{tenant_id}"))
            return SimpleNamespace(gateway=assets.gateway, breaker=breaker, compiler=assets.compiler, contracts=assets.contracts,
                                   context=assets.context, ontology=assets.ontology, vocabulary=assets.vocabulary)
        context, ontology = self._context(tenant_id)
        gateway, breaker = self._gateway(tenant_id)
        return SimpleNamespace(gateway=gateway, breaker=breaker, compiler=self.compiler, contracts=self.contracts, context=context,
                               ontology=ontology, vocabulary=self.vocabularies.get(tenant_id))

    def _gateway(self, tenant_id: str) -> tuple[Any, CircuitBreaker]:
        """The gateway for this tenant and its breaker. A connected tenant gets its own breaker, so one tenant's warehouse failing
        never opens the circuit for another."""
        own = self.gateway_for_tenant(tenant_id) if self.gateway_for_tenant else None
        if own is None:
            return self.gateway, self.warehouse_breaker
        return own, self._tenant_breakers.setdefault(tenant_id, CircuitBreaker(f"warehouse:{tenant_id}"))

    def nodes(self, identity: AnalyticsIdentity, request: BootstrapRequest) -> dict:
        t = self._tenant(identity.tenant_id)
        context, ontology = t.context, t.ontology
        gateways = {t.gateway.dialect: ResilientGateway(t.gateway, breaker=t.breaker)}

        def go(ni, nxt):
            return NodeOutput(run_id=ni.run_id, node_id=ni.node_id, status="completed", next_node=nxt)

        return {
            "create": lambda ni: go(ni, "bootstrap"),
            "bootstrap": identity_bootstrap_node(request),
            "retrieve": context_retrieval_node(FixedSnapshots(context, ontology), SnapshotSearch(context)),
            "extract_intent": structured_intent_node(
                ResilientModelClient(metered(self.model_factory(request.request_id), self.usage, identity.tenant_id), breaker=self.model_breaker),
                vocabulary=t.vocabulary,
            ),
            "resolve": ontology_resolution_node(t.contracts, FixedOntology(ontology), coverage_tenants=self.coverage_tenants, confirm_tenants=self.confirm_tenants),
            "clarify": clarification_node(),
            "plan": analytics_plan_node(t.contracts),
            "validate": certified_intent_node(t.contracts),
            "policy": policy_node(t.contracts, identity, self.policy_values, review_store=self.control),
            "compile": compile_node(t.compiler, self.plans, self.policy_values),
            "estimate": estimate_node(
                self.plans,
                GatewayCostEstimator(gateways),
                approval_threshold=self.review_threshold,
                review_store=self.control,
                requested_by=identity.user_id,
            ),
            "approve": review_decision_node(self.control),
            "execute": fake_execution_node(
                GatewayExecutor(self.plans, gateways, self.results, ExecutionLimits(max_cost_units=self.execution_max_cost_units), tenant_id=identity.tenant_id)
            ),
            "result_validate": result_validation_node(
                self.plans,
                self.results,
                t.contracts,
                self.control_totals,
                report_sink=lambda ni, report: self.reports.put(ni.tenant_id, ni.run_id, report),
                min_cohort=self.min_cohort,
            ),
            "explain": explain_node(self.results, t.contracts, self.plans, self.explainer, self.explanations),
        }

    def control_totals(self, node_input, intent, contract):
        t = self._tenant(node_input.tenant_id)
        return run_control_totals(
            intent,
            contract,
            compile_plan=lambda i, c: t.compiler.compile(i),
            gateway=t.gateway,
            limits=ExecutionLimits(max_cost_units=self.execution_max_cost_units),
        )

    def runner(self, identity: AnalyticsIdentity, request: BootstrapRequest) -> AgentGraphRunner:
        return AgentGraphRunner(self.control, governed_graph_v2(self.nodes(identity, request)))

    def new_state(self, request: BootstrapRequest, run_id: str, purpose: str):
        context = self._tenant(request.identity.tenant_id).context
        budget = RunBudget(
            deadline=datetime.now(timezone.utc) + timedelta(seconds=self.run_seconds),
            max_transitions=40,
            max_cost_units=self.max_cost_units,
            max_context_tokens=2_000,
        )
        return new_governed_run_state(
            FixedSnapshots(context, None), request, run_id=run_id, purpose=purpose, budget=budget
        )

    def answer_for(self, state):
        try:
            return AnswerMaterial(
                self.results.get(state.tenant_id, state.run_id, state.execution_reference),
                self.explanations.get(state.tenant_id, state.run_id),
                built_in_limits(self._tenant(state.tenant_id).contracts, state.intent),
                metric_units(self._tenant(state.tenant_id).contracts, state.intent),
                applied_joins(self.plans, state),
                analysis_evidence(self._tenant(state.tenant_id).contracts, state.intent),
            )
        except LookupError:
            return None

    def service(self) -> GovernedAnalyzeService:
        return GovernedAnalyzeService(
            self.control,
            runner_factory=self.runner,
            state_factory=self.new_state,
            answers=self,
            sealer=EvidenceSealer(self.control, self.evidence, self.reports),
            run_id_key=self.run_id_key,
            require_run_id_key=self.require_run_id_key,
            refusal_recorder=self.refusal_recorder,
            standard=self.standard,
            usage=self.usage,
        )

    def current_contract(self, tenant_id: str):
        """The tenant's newest certified version (by version string: a date, then a counter for versions certified from answers)."""
        from app.runtime.certify_answer import _version_key

        documents = [d for d in self.contracts.documents() if d.contract.tenant_id == tenant_id]
        if not documents:
            raise LookupError("no certified contract for this tenant")
        return max(documents, key=lambda d: _version_key(d.contract.version))

    def install_certified(self, document) -> None:
        """Make a version certified from an answer live: write it to the registry the compiler reads, then switch the tenant's contracts, context and
        vocabulary to it. The previous version stays in the registry and in `contracts`, unchanged."""
        from app.runtime.certify_answer import CertifyError

        tenant = document.contract.tenant_id
        if self.assets_for_tenant and self.assets_for_tenant(tenant) is not None:
            raise CertifyError(409, "not_supported_for_connected_tenants", "certifying from an answer is built for the local DuckDB workspace only")
        root = Path(self.compiler.registry.root) / "contracts"
        target = root / f"{document.contract.id}-{document.contract.version}.json"
        if target.exists():
            raise CertifyError(409, "version_exists", "this contract version already exists")
        root.mkdir(parents=True, exist_ok=True)
        target.write_text(document.model_dump_json(indent=2) + "\n")
        self.contracts.add(document)
        self.contexts = {**self.contexts, tenant: context_from_contract(document)}
        self.vocabularies = {**self.vocabularies, tenant: certified_vocabulary(document)}

    def certify_service(self, *, single_person_tenants: frozenset[str] = frozenset()):
        """Verify and certify (S3) over this runtime's standard answers; None when standard answers are off (the deployed default)."""
        if self.standard is None:
            return None
        from app.runtime.certify_answer import CertifyService

        return CertifyService(self.standard, current=self.current_contract, certified_gateway=lambda tenant: self._tenant(tenant).gateway,
                              adapter=self.compiler.adapter, install=self.install_certified, single_person_tenants=single_person_tenants)

    def recipe_service(self):
        from app.runtime.recipes import RecipeService

        return RecipeService(self.service(), lambda tenant_id: self._tenant(tenant_id).contracts)

    def feedback_service(self) -> FeedbackService:
        return FeedbackService(self.control, self.evidence, FeedbackStore(self.control.engine), self.contracts)


def _contract_documents(registry_path: str, wanted: list[str]):
    registry = SemanticRegistry(registry_path)
    documents = []
    for item in wanted:
        contract_id, _, version = item.partition("@")
        documents.append(registry.get_certified(contract_id.strip(), version.strip()))
    return documents


def migrate(database_url: str, service_root: Path | None = None) -> None:
    from alembic import command
    from alembic.config import Config

    root = service_root or Path(__file__).resolve().parents[2]
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "alembic"))
    config.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))  # configparser treats % as interpolation
    import os

    previous = os.environ.get("ANALYTICS_CONTROL_DB_URL")
    os.environ["ANALYTICS_CONTROL_DB_URL"] = database_url
    try:
        command.upgrade(config, "head")
    finally:
        if previous is None:
            os.environ.pop("ANALYTICS_CONTROL_DB_URL", None)
        else:
            os.environ["ANALYTICS_CONTROL_DB_URL"] = previous


def _build_refusal_recorder(settings: Any, control_engine: Any) -> Any:
    """E3, opt-in: a recorder that counts coverage refusals by salted word hash. Off unless enabled; enabling it without a key fails the start-up."""
    if not getattr(settings, "ANALYTICS_REFUSAL_BACKLOG_ENABLED", False):
        return None
    key = (getattr(settings, "ANALYTICS_REFUSAL_BACKLOG_KEY", None) or "").encode()
    if len(key) < 32:
        raise RuntimeError("ANALYTICS_REFUSAL_BACKLOG_KEY must be at least 32 bytes when the refusal backlog is enabled")
    from app.runtime.refusal_backlog import BacklogRecorder, SqlBacklogStore, tenant_salt

    return BacklogRecorder(SqlBacklogStore(control_engine), lambda tenant_id: tenant_salt(key, tenant_id))


def build_pilot_runtime(
    settings: Any, *, model_factory: Callable[[str], Any] | None = None, verifier: Any = None,
    gateway_for_tenant: Callable[[str], Any | None] | None = None,
    assets_for_tenant: Callable[[str], TenantAssets | None] | None = None,
) -> V2Runtime:
    """Everything is read from settings; `model_factory` and `verifier` can be injected (tests). `gateway_for_tenant` is the connected-
    warehouse resolver (`app.connect.runtime_gateway.connected_gateway_resolver`); without it every tenant uses the pilot warehouse."""
    if not settings.ANALYTICS_CONTROL_DB_URL or not settings.ANALYTICS_DB_URL:
        raise RuntimeError("ANALYTICS_CONTROL_DB_URL and ANALYTICS_DB_URL are required for the governed runtime")
    if settings.ANALYTICS_MIGRATE_ON_START:
        migrate(settings.ANALYTICS_CONTROL_DB_URL)
    control_engine = create_engine(settings.ANALYTICS_CONTROL_DB_URL, pool_pre_ping=True)
    documents = _contract_documents(
        settings.ANALYTICS_SEMANTIC_REGISTRY_PATH, [c for c in settings.ANALYTICS_V2_CONTRACTS.split(",") if c.strip()]
    )
    if not documents:
        raise RuntimeError("ANALYTICS_V2_CONTRACTS must name at least one certified contract (id@version)")
    contexts = {}
    vocabularies = {}
    for document in documents:
        if document.contract.tenant_id in contexts:
            raise RuntimeError("the pilot wiring serves one certified contract per analytics tenant")
        contexts[document.contract.tenant_id] = context_from_contract(document)
        vocabularies[document.contract.tenant_id] = certified_vocabulary(document)
    tables = sorted({d.physical_name for doc in documents for d in doc.contract.datasets})
    warehouse = PostgresGateway(create_engine(settings.ANALYTICS_DB_URL, pool_pre_ping=True), allowed_tables=tables)
    if model_factory is None:
        from app.llm_structured import OpenAIStructuredClient

        if settings.AZURE_OPENAI_ENDPOINT:
            client = OpenAIStructuredClient.azure(
                endpoint=settings.AZURE_OPENAI_ENDPOINT,
                api_key=settings.AZURE_OPENAI_API_KEY or "",
                api_version=settings.AZURE_OPENAI_API_VERSION,
                deployment=settings.AZURE_OPENAI_DEPLOYMENT,
                reasoning_effort=settings.AZURE_OPENAI_REASONING_EFFORT,
            )
        else:
            client = OpenAIStructuredClient.openai_compatible(
                api_key=settings.ANALYTICS_LLM_API_KEY or settings.OPENAI_API_KEY or "",
                model=settings.ANALYTICS_LLM_MODEL,
                base_url=settings.ANALYTICS_LLM_BASE_URL,
            )
        model_factory = lambda _request_id: client  # noqa: E731
    if verifier is None:
        from app.security.entra import EntraVerifier

        tenant = settings.ENTRA_TENANT_ID
        verifier = EntraVerifier(
            issuer=f"https://login.microsoftonline.com/{tenant}/v2.0",
            audience=settings.ENTRA_AUDIENCE,
            jwks_url=f"https://login.microsoftonline.com/{tenant}/discovery/v2.0/keys",
            tenant_map=json.loads(settings.ANALYTICS_TENANT_MAP),
            role_map={
                k: (list(v[0]), list(v[1]))
                for k, v in (
                    json.loads(settings.ANALYTICS_ROLE_MAP) if settings.ANALYTICS_ROLE_MAP else DEFAULT_ROLE_MAP
                ).items()
            },
        )
    refusal_recorder = _build_refusal_recorder(settings, control_engine)
    runtime = GovernedRuntime(
        control=ControlStore(control_engine, lease_seconds=settings.ANALYTICS_LEASE_SECONDS),
        evidence=EvidenceStore(control_engine),
        gateway=warehouse,
        compiler=CertifiedIntentCompiler(
            settings.ANALYTICS_SEMANTIC_REGISTRY_PATH,
            PostgreSQLCompilerAdapter(min_cohort=settings.ANALYTICS_MIN_COHORT),
        ),
        contracts=CertifiedContracts(documents),
        contexts=contexts,
        vocabularies=vocabularies,
        model_factory=model_factory,
        review_threshold=settings.ANALYTICS_REVIEW_COST_THRESHOLD,
        max_cost_units=settings.ANALYTICS_RUN_MAX_COST_UNITS,
        execution_max_cost_units=settings.ANALYTICS_EXECUTION_MAX_COST_UNITS,
        min_cohort=settings.ANALYTICS_MIN_COHORT,
        run_id_key=settings.ANALYTICS_RUN_ID_KEY.encode() if settings.ANALYTICS_RUN_ID_KEY else None,
        require_run_id_key=settings.ENV != "dev",
        gateway_for_tenant=gateway_for_tenant,
        assets_for_tenant=assets_for_tenant,
        coverage_tenants=frozenset(t.strip() for t in (getattr(settings, "ANALYTICS_INTENT_COVERAGE_TENANTS", "") or "").split(",") if t.strip()),
        refusal_recorder=refusal_recorder,
        confirm_tenants=frozenset(t.strip() for t in (getattr(settings, "ANALYTICS_INTERPRETATION_CONFIRM_TENANTS", "") or "").split(",") if t.strip()),
        usage=limiter_from_settings(getattr(settings, "ANALYTICS_USAGE_LIMITS", ""), store=SqlUsageStore(control_engine)),
    )
    started = time.monotonic()
    service = runtime.service()
    v2 = V2Runtime(
        service=service,
        verifier=verifier,
        feedback=runtime.feedback_service(),
        briefs=ReviewBriefService(runtime.control, runtime.plans),
        recipes=runtime.recipe_service(),
    )
    v2.governed = runtime  # type: ignore[attr-defined]  # kept for the purge job and diagnostics
    v2.started_seconds = time.monotonic() - started  # type: ignore[attr-defined]
    return v2
