"""Contract review judges the question the way the runtime does (follow-up to WP-E7, PR 232).

Contract review replays a recorded intent against a contract version and runs the echo and coverage checks itself. Before this change it ran the coverage
check without the operator words and the filter-to-dimension map the runtime passes, so it refused filter questions the runtime answers. Both now call
`coverage_positions`. These tests drive the real runtime resolution node and `verdict_for` on the same cases and require the same verdict.

The contract is the WP-D1 synthetic star draft, marked certified in memory as a TEST FIXTURE only (see `test_intent_coverage_operators`); nothing here
certifies it."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from reference_stack import synthetic_star_contract as star

from app.context.registry_context import context_from_contract
from app.contract_review import EvalCase, verdict_for
from app.runtime import ontology_resolution_node
from packages.platform_contracts.agent_runtime import NodeInput, RunBudget
from packages.platform_contracts.semantic import SemanticRegistryDocument

QUESTION_CHECKS = ("intent_echo_mismatch", "intent_coverage_mismatch")


def _document() -> SemanticRegistryDocument:
    raw = star.build().model_dump(mode="json")
    raw["lifecycle"] = "certified"
    for metric in raw["contract"]["metrics"]:
        metric["certification"] = "certified"
    return SemanticRegistryDocument.model_validate(raw)


DOC = _document()
ONT = context_from_contract(DOC)[1]
TENANT = DOC.contract.tenant_id


def by(*dimensions):
    return [{"dimension_id": d} for d in dimensions]


def reading(metric, dataset="orders", **kw):
    return {"query_id": "q", "tenant_id": TENANT, "dataset_id": dataset, "metrics": [{"metric_id": metric}],
            "semantic_contract": {"contract_id": DOC.contract.id, "contract_version": DOC.contract.version}, "limit": 1000, **kw}


APP = [{"field_id": "orders.platform", "operator": "equals", "values": ["app"]}]
RANK = {"operator": "rank", "metric_id": "order_count", "partition_dimension_id": "country"}
SORT = [{"target_kind": "metric", "target_id": "order_value", "direction": "desc"}]

# (case id, question, recorded intent, should the runtime accept it?) - the WP-E7 echo cases (`test_intent_echo_e7.py`) and their near misses.
E7_CASES = [
    ("order-city-by", "What is the gross sales by order city?", reading("gross_sales", "order_items", group_by=by("order_city")), True),
    ("order-city-each", "What is the gross sales for each order city?", reading("gross_sales", "order_items", group_by=by("order_city")), True),
    ("order-city-near", "What is the gross sales by order city?", reading("gross_sales", "order_items", group_by=by("platform")), False),
    ("long-name", "What is the order value per city at order time?", reading("order_value", group_by=by("city_at_order_time")), True),
    ("long-name-near", "What is the order value per city at order time?", reading("order_value", group_by=by("order_city")), False),
    ("rank-by-metric", "Within each country, how do the platforms rank by number of orders?",
     reading("order_count", group_by=by("country", "platform"), analysis=RANK), True),
    # owner decision 2026-12-22: a plain sort by the metric returned is the ordering (narrow rule); the near misses keep the old refusal
    ("plain-sort-ordering", "Top 5 restaurant names by order value?", reading("order_value", group_by=by("restaurant_name"), sort=SORT, limit=5), True),
    ("plain-sort-no-sort", "How many orders by order value?", reading("order_count"), False),
    ("plain-sort-direction-mismatch", "Lowest 5 restaurant names by order value?", reading("order_value", group_by=by("restaurant_name"), sort=SORT, limit=5), False),
    ("filter-by-dimension-name", "What is the gross sales by cuisine for the app platform?",
     reading("gross_sales", "order_items", group_by=by("cuisine"), filters=APP), True),
    ("filter-near", "What is the gross sales by cuisine for the app order city?",
     reading("gross_sales", "order_items", group_by=by("cuisine"), filters=APP), False),
    # the same pair on one dataset, so that this repository's DuckDB compiler (intent-dataset groupings only) can compile the answer
    ("filter-one-dataset", "What is the order value by country for the app platform?", reading("order_value", group_by=by("country"), filters=APP), True),
    ("filter-one-dataset-near", "What is the order value by country for the app order city?",
     reading("order_value", group_by=by("country"), filters=APP), False),
]


def runtime_refusal(question: str, intent: dict) -> str:
    """The runtime's question-check refusal code for this reading, or "" when it passes both checks. Coverage on for every tenant."""
    contracts = SimpleNamespace(get_certified=lambda *_: SimpleNamespace(contract=DOC.contract))
    ontologies = SimpleNamespace(get=lambda *_: ONT)
    node_input = NodeInput(run_id="run-1", tenant_id=TENANT, purpose="analysis", node_id="resolve", state_version=1, request_text=question,
                           context_snapshot_id=ONT.snapshot_id, payload={"intent": intent},
                           remaining_budget=RunBudget(deadline=datetime.now(UTC) + timedelta(hours=1)))
    output = ontology_resolution_node(contracts, ontologies, coverage_tenants=frozenset({"*"}))(node_input)
    if output.status == "completed":
        return ""
    assert output.error is not None
    assert output.error.code in QUESTION_CHECKS, output.error  # anything else would mean the fixture, not the check, refused
    return output.error.code


def review(case_id: str, question: str, intent: dict) -> str:
    """Contract review's question-check refusal code, or "" when the case gets past both checks."""
    verdict = verdict_for(EvalCase(case_id=case_id, question=question, recorded_intent=intent, expect={"outcome": "answered"}), DOC)
    return verdict.code if verdict.code in QUESTION_CHECKS else ""


@pytest.mark.parametrize(("case_id", "question", "intent", "accepted"), E7_CASES, ids=[c[0] for c in E7_CASES])
def test_contract_review_gives_the_runtime_verdict_on_the_e7_cases(case_id, question, intent, accepted):
    runtime = runtime_refusal(question, intent)
    assert (runtime == "") is accepted  # the runtime still behaves as WP-E7 says
    assert review(case_id, question, intent) == runtime  # and contract review agrees, refusal code included


def test_a_filter_question_the_runtime_answers_is_now_answered_by_contract_review():
    case_id, question, intent, _ = E7_CASES[11]
    verdict = verdict_for(EvalCase(case_id=case_id, question=question, recorded_intent=intent, expect={"outcome": "answered"}), DOC)
    assert verdict.outcome == "answered" and verdict.metric_ids == ("order_value",)  # it was intent_coverage_mismatch on "platform" before


def test_the_near_miss_the_runtime_refuses_is_still_refused_by_contract_review():
    case_id, question, intent, _ = E7_CASES[12]
    verdict = verdict_for(EvalCase(case_id=case_id, question=question, recorded_intent=intent, expect={"outcome": "answered"}), DOC)
    assert verdict.outcome == "refused" and verdict.code == "intent_coverage_mismatch"
