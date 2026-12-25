"""The security-review bar for one standard-answers pilot tenant (`standard_path_pilot_bar`, 2026-12-12): the wiring refuses to build
without every control, every standard answer and fix-my-query request writes a durable audit event before it is shown, fix-my-query is
off by default, and a run with a purpose the contract does not allow gets no standard answer."""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from tests.test_list_answers import folder as folder  # noqa: F401, PLC0414 - a module fixture
from tests.test_usage_limits import limiter

from app.connect.sql_store import SqlAuditChain
from app.execution.duckdb_gateway import DuckDBGateway
from app.runtime.pilot_wiring import migrate
from app.runtime.standard_answers import AUDIT_UNAVAILABLE, StandardAnswerService, TenantData, describe_parquet
from app.runtime.standard_pilot import PilotBarNotMet, build_pilot_standard, entitlement_fault
from app.security.audit import AuditChain
from packages.platform_contracts.semantic import SemanticRegistryDocument

CONTRACT = Path(__file__).resolve().parents[1] / "semantic_registry_online_retail/contracts/online-retail-ii-v4.json"
TENANT = "retail"
SQL = "SELECT count(*) AS n FROM lesson_sessions"


class Writer:
    def __init__(self, sql: str = SQL) -> None:
        self.sql, self.calls = sql, 0

    def complete_json(self, *, prompt, schema, max_tokens):  # noqa: ARG002
        self.calls += 1
        return {"sql": self.sql, "reading": "how many sessions"}


class Broken(AuditChain):
    def append(self, *args, **kwargs):
        raise RuntimeError("database down")


@pytest.fixture
def document() -> SemanticRegistryDocument:
    return SemanticRegistryDocument.model_validate(json.loads(CONTRACT.read_text()))


@pytest.fixture
def audit(tmp_path) -> SqlAuditChain:
    url = f"sqlite:///{tmp_path / 'control.db'}"
    migrate(url)
    return SqlAuditChain(create_engine(url))


def data(folder, *, hidden=frozenset({"customer_id"}), **over) -> TenantData:  # noqa: F811
    path = folder / "lesson_sessions.parquet"
    return TenantData(gateway=DuckDBGateway({"lesson_sessions": path}, allowed_root=folder, hidden_columns=hidden, isolated=True),
                      tables=describe_parquet({"lesson_sessions": path}), restricted_columns=frozenset({"customer_id"}), **over)


def refused_run(run_id="run-1", purpose="analytics") -> SimpleNamespace:
    """A run the certified path refused because its definitions do not cover the question: eligible for a standard answer."""
    return SimpleNamespace(
        status="terminal", terminal_outcome=SimpleNamespace(kind="failed"), clarification_state={}, purpose=purpose,
        errors=[SimpleNamespace(code="intent_coverage_mismatch", message_reference="")], tenant_id=TENANT, run_id=run_id,
        request_text="How many lesson sessions were there?", request_id="ana:req-1",
    )


def build(document, audit, folder, writer=None, **over):  # noqa: F811
    args = {"tenant_id": TENANT, "document": document, "data": data(folder), "audit": audit, "usage": limiter(),
            "client_for": lambda _rid: writer or Writer(), "model_version": "scripted"}
    return build_pilot_standard(**{**args, **over})


# ---- the wiring refuses to start without every control ----


def test_the_retail_contract_meets_the_bar_and_the_service_is_built(document, audit, folder):  # noqa: F811
    assert entitlement_fault(document) is None
    service = build(document, audit, folder)
    assert service.data_for(TENANT).purposes == frozenset({"analytics"}) and service.data_for("other") is None


def test_an_in_memory_audit_chain_is_refused(document, folder):  # noqa: F811
    with pytest.raises(PilotBarNotMet, match="durable SqlAuditChain"):
        build(document, AuditChain(), folder)


def test_no_rate_and_spend_limits_is_refused(document, audit, folder):  # noqa: F811
    with pytest.raises(PilotBarNotMet, match="rate and spend limits"):
        build(document, audit, folder, usage=None)


def test_list_answers_on_is_refused(document, audit, folder):  # noqa: F811
    with pytest.raises(PilotBarNotMet, match="list answers must stay off"):
        build(document, audit, folder, data=data(folder, list_answers=object()))


def test_restricted_columns_not_hidden_at_the_gateway_are_refused(document, audit, folder):  # noqa: F811
    with pytest.raises(PilotBarNotMet, match="not hidden at the gateway"):
        build(document, audit, folder, data=data(folder, hidden=frozenset()))


def test_data_that_does_not_list_the_contracts_restricted_columns_is_refused(document, audit, folder):  # noqa: F811
    path = folder / "lesson_sessions.parquet"
    bare = TenantData(gateway=DuckDBGateway({"lesson_sessions": path}, allowed_root=folder, isolated=True), tables=describe_parquet({"lesson_sessions": path}))
    with pytest.raises(PilotBarNotMet, match="every restricted or confidential column"):
        build(document, audit, folder, data=bare)


def test_data_that_does_not_list_the_contracts_named_keys_is_refused(audit, folder):  # noqa: F811
    from reference_stack import synthetic_star_contract as star

    from app.context.registry_context import certified_named_keys

    raw = star.build().model_dump(mode="json")
    raw["lifecycle"] = "certified"  # in memory only: the draft on disk stays a draft
    synthetic = SemanticRegistryDocument.model_validate(raw)
    hidden = frozenset(star.RESTRICTED)
    bare = TenantData(
        gateway=DuckDBGateway({"lesson_sessions": folder / "lesson_sessions.parquet"}, allowed_root=folder, hidden_columns=hidden, isolated=True),
        tables=describe_parquet({"lesson_sessions": folder / "lesson_sessions.parquet"}), restricted_columns=hidden)
    with pytest.raises(PilotBarNotMet, match="every key column its contract names"):
        build(synthetic, audit, folder, data=bare, tenant_id="tenant-a")
    named = dataclasses.replace(bare, named_keys=certified_named_keys(synthetic))
    build(synthetic, audit, folder, data=named, tenant_id="tenant-a")  # with them listed, the bar's other checks pass for this contract


def test_another_tenants_contract_is_refused(document, audit, folder):  # noqa: F811
    with pytest.raises(PilotBarNotMet, match="certified contract"):
        build(document, audit, folder, tenant_id="someone-else")


def test_a_filter_set_from_the_person_is_a_row_level_entitlement_and_is_refused(document, audit, folder):  # noqa: F811
    by_person = document.contract.filters[0].model_copy(update={"id": "own_region", "value_source": "identity_claim", "literal_value": None})
    contract = document.contract.model_copy(update={"filters": [*document.contract.filters, by_person]})
    with pytest.raises(PilotBarNotMet, match=r"filters set from the request or the person \(own_region\)"):
        build(document.model_copy(update={"contract": contract}), audit, folder)


def test_policies_with_different_purposes_are_purpose_entitlements_and_are_refused(document, audit, folder):  # noqa: F811
    finance = document.contract.policies[0].model_copy(update={"id": "finance_only", "allowed_purposes": ["finance"]})
    contract = document.contract.model_copy(update={"policies": [*document.contract.policies, finance]})
    with pytest.raises(PilotBarNotMet, match="different purposes"):
        build(document.model_copy(update={"contract": contract}), audit, folder)


# ---- audit, purposes and fix-my-query at run time ----


def test_a_standard_answer_writes_a_durable_audit_event_with_the_sql_and_no_values(document, audit, folder):  # noqa: F811
    record = build(document, audit, folder).answer(refused_run())
    assert record.status == "answered" and record.sql == SQL
    [event] = audit.events
    assert event.event_id == f"standard-answer:{TENANT}:run-1" and event.event_type == "standard_answer"
    assert event.tenant_id == TENANT and event.actor_id == "ana" and audit.verify() is True
    assert event.payload["attempts"] == [{"sql": SQL, "outcome": "answered", "reason": ""}] and event.payload["rows"] == 1
    assert event.payload["run_id"] == "run-1" and event.payload["model_version"] == "scripted"
    text = json.dumps(event.payload)
    assert "How many lesson sessions" not in text and str(record.result.rows[0][0]) not in text.replace(SQL, "")  # no words, no values


def test_an_answer_whose_audit_event_cannot_be_written_is_not_shown(folder):  # noqa: F811
    service = StandardAnswerService(lambda _rid: Writer(), lambda _t: data(folder), audit=Broken())
    record = service.answer(refused_run())
    assert record.status == "failed" and record.reason == AUDIT_UNAVAILABLE and record.sql is None and record.result is None


def test_a_run_with_a_purpose_the_contract_does_not_allow_gets_no_standard_answer(document, audit, folder):  # noqa: F811
    writer = Writer()
    assert build(document, audit, folder, writer=writer).answer(refused_run(purpose="marketing")) is None
    assert writer.calls == 0 and audit.events == []


def test_fix_my_query_is_off_for_the_pilot_and_off_by_default(document, audit, folder):  # noqa: F811
    assert build(document, audit, folder).fix_query(TENANT, "q", SQL, person="ana") is None
    assert StandardAnswerService(lambda _rid: Writer(), lambda _t: data(folder)).fix_query(TENANT, "q", SQL) is None
    assert audit.events == []


def test_fix_my_query_where_switched_on_is_audited(audit, folder):  # noqa: F811
    service = StandardAnswerService(lambda _rid: Writer(), lambda _t: data(folder), audit=audit, fix_query_tenants=frozenset({TENANT}))
    assert service.fix_query(TENANT, "q", SQL, person="ana").status == "answered"
    assert service.fix_query("other", "q", SQL) is None
    [event] = audit.events
    assert event.event_type == "fix_query" and event.actor_id == "ana" and event.payload["attempts"][0]["sql"] == SQL
