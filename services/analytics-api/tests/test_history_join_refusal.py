"""WP-E7: a history join with no profiled evidence is a refusal with a reason, not "The run failed." (found by WP-F1).

The join itself still does not run: the compiler refuses it (`unsafe_join`, unchanged); only what the person is told changes. The contract is the
WP-D1 synthetic star draft as the F1 evaluation fixture, with the history join's evidence removed. A TEST FIXTURE: nothing is certified."""

from __future__ import annotations

import json

import pytest
from reference_stack import e2e_duckdb as e
from reference_stack import e2e_patterns_eval as pe
from reference_stack import synthetic_star_contract as star

from packages.platform_contracts.semantic import SemanticRegistryDocument


@pytest.fixture(scope="module")
def data(tmp_path_factory):
    return pe.generate(tmp_path_factory.mktemp("star"))


def _ask(data, tmp_path, evidence: bool):
    raw = pe.fixture_document(data).model_dump(mode="json")
    if not evidence:
        next(j for j in raw["contract"]["joins"] if j["id"] == pe.HISTORY_JOIN)["evidence"] = None
    document = SemanticRegistryDocument.model_validate(raw)
    case = e.Case("H1", "What is the order value for every city at order time?", "answer")
    intent = json.loads(pe.CERTIFIED_REPLIES.read_text())["replies"]["P38"]
    dataset = e.Dataset("food-delivery-star", document, star.sources(data), (case,), certified_by_owner=False)
    return e.Env(dataset, tmp_path / "work", {"H1": intent}, cost_cap=1e12).ask(case)["outcome"]


def test_a_history_join_without_evidence_is_refused_with_a_reason(data, tmp_path):
    outcome = _ask(data, tmp_path, evidence=False)
    assert outcome["outcome"] == "refuse", outcome
    assert outcome["reason_code"] == "unsupported_request"
    assert "history join" in outcome["explanation"] and "result" not in outcome


def test_the_same_question_with_its_evidence_is_answered(data, tmp_path):
    assert _ask(data, tmp_path, evidence=True)["outcome"] == "answer"
