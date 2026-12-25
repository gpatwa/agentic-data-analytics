"""A certified answer that stops at its row limit says so (2026-12-21, from P24 in the 2026-12-19 live run).

The live model read "Which order cities had a number of orders on at least 5 consecutive days?" with the default limit of 100; the answer key has
166 runs, so the certified answer was cut short. The result check already warned (`limit_reached`), but only the evidence record and agents saw it.
Now the answer carries `evidence.rows_capped_at` and the web app shows a note. Synthetic star data (WP-D1), the draft marked certified in memory only."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from reference_stack import e2e_duckdb as e
from reference_stack import e2e_patterns_eval as pe

from app.runtime.analyze_service import _rows_capped_at

GROUPED = {"group_by": [{"dimension_id": "order_city"}], "limit": 100}


def rows(n, truncated=False):
    return SimpleNamespace(row_count=n, truncated=truncated)


def test_set_only_when_a_grouped_answer_has_exactly_its_limit():
    assert _rows_capped_at(GROUPED, rows(100)) == 100
    assert _rows_capped_at({**GROUPED, "limit": 5}, rows(5)) == 5
    assert _rows_capped_at(GROUPED, rows(99)) is None
    assert _rows_capped_at(GROUPED, rows(100, truncated=True)) is None  # a truncated result is blocked by the result check, never answered
    assert _rows_capped_at({"limit": 100}, rows(100)) is None  # no grouping and no analysis: not a slice of groups
    assert _rows_capped_at({"analysis": {"operator": "consecutive_periods"}}, rows(100)) == 100  # default limit
    assert _rows_capped_at(None, rows(0)) is None


@pytest.fixture(scope="module")
def star(tmp_path_factory):
    return pe.generate(tmp_path_factory.mktemp("star"))


def _ask(star, tmp_path, limit):
    reading = {**json.loads(pe.CERTIFIED_REPLIES.read_text())["replies"]["P24"], "limit": limit}
    case = e.Case("P24", "Which order cities had a number of orders on at least 5 consecutive days?", "answer")
    env = pe._env(star, tmp_path, {"P24": reading}, None, (case,))
    return env.ask(case)["outcome"]


def test_p24_at_the_live_limit_says_more_rows_may_exist(star, tmp_path):
    outcome = _ask(star, tmp_path, 100)
    assert outcome["outcome"] == "answer" and outcome["certified"] is True
    assert outcome["result"]["row_count"] == 100
    assert outcome["evidence"]["rows_capped_at"] == 100


def test_p24_with_room_for_every_run_has_no_cap(star, tmp_path):
    outcome = _ask(star, tmp_path, 1000)
    assert outcome["outcome"] == "answer" and outcome["result"]["row_count"] == 166
    assert outcome["evidence"].get("rows_capped_at") is None
