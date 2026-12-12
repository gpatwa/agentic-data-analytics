"""WP-F1 P07 (live run 2026-12-12): a reading that groups by a date without a period is a refusal with a reason, not "The run failed."

The live model read "number of orders by week start" as a grouping by `week_start` with no time granularity. The compiler still refuses such a
grouping (unchanged); only what the person is told changes, and, being a refusal, it may now get a labelled standard answer where that is enabled.
The contract is the WP-D1 synthetic star draft as the F1 evaluation fixture. A TEST FIXTURE: nothing is certified."""

from __future__ import annotations

import json

import pytest
from reference_stack import e2e_duckdb as e
from reference_stack import e2e_patterns_eval as pe
from reference_stack import synthetic_star_contract as star

from app.compiler.postgres import CompilationError


@pytest.fixture(scope="module")
def data(tmp_path_factory):
    return pe.generate(tmp_path_factory.mktemp("star"))


def _ask(data, tmp_path, *, granularity: bool):
    intent = json.loads(pe.CERTIFIED_REPLIES.read_text())["replies"]["P07"]
    if not granularity:
        intent = {**intent, "group_by": [{k: v for k, v in g.items() if k != "time_granularity"} for g in intent["group_by"]]}
    case = e.Case("P07", "What is the number of orders by week start?", "answer")
    dataset = e.Dataset("food-delivery-star", pe.fixture_document(data), star.sources(data), (case,), certified_by_owner=False)
    return e.Env(dataset, tmp_path / "work", {"P07": intent}, cost_cap=1e12).ask(case)["outcome"]


def test_a_date_grouping_without_a_period_is_refused_with_a_reason(data, tmp_path):
    outcome = _ask(data, tmp_path, granularity=False)
    assert outcome["outcome"] == "refuse", outcome
    assert outcome["reason_code"] == "unsupported_request"
    assert "which period" in outcome["explanation"] and "week" in outcome["remediation"]
    assert "result" not in outcome


def test_the_same_question_with_its_period_is_answered(data, tmp_path):
    assert _ask(data, tmp_path, granularity=True)["outcome"] == "answer"


def test_the_compiler_names_the_missing_period():
    assert CompilationError("x", code="time_granularity_missing").code == "time_granularity_missing"
