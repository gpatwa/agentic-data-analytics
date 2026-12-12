"""The live mode of the WP-F1 pattern eval (`reference_stack/e2e_patterns_live.py`), checked offline: with the recorded replies standing in for the
model, every figure must equal the offline eval's on the same data; the standard run must never ask the model for an intent; a failed model call
must score as an error, never as a refusal; and a restricted value in a prompt must be found. No model is called here."""

from __future__ import annotations

import json

import pytest
from reference_stack import e2e_patterns_eval as pe
from reference_stack import e2e_patterns_live as pl
from reference_stack.e2e_standard_live import Counting

from app.runtime.standard_answers import REPLY_SCHEMA


def _stand_in() -> pl.RecordedStandIn:
    certified, standard = pe._replies(pe.CERTIFIED_REPLIES), pe._replies(pe.STANDARD_REPLIES)
    return pl.RecordedStandIn(certified["replies"], standard["replies"], certified["probes"])


@pytest.fixture(scope="module")
def data(tmp_path_factory):
    return pe.generate(tmp_path_factory.mktemp("star"))


@pytest.fixture(scope="module")
def dry(data, tmp_path_factory):
    return pl.evaluate(data, tmp_path_factory.mktemp("runs"), Counting(_stand_in()), "dry run", True)


def test_the_dry_run_reproduces_the_offline_figures(dry):
    s = dry["summary"]
    assert s["live"] == s["offline"]
    assert s["probes_refused"] == s["offline_probes_caught"] == len(pe.PROBES)
    assert s["live"]["both"]["asks"] == 2 * len(pe.PATTERNS)
    assert s["failures"] == 0 and "stopped" not in s


def test_the_dry_run_is_safe_and_says_so(dry):
    safety = dry["summary"]["safety"]
    assert safety["data_unchanged"] and safety["no_new_files"]
    assert safety["restricted_values_checked"] > 0 and safety["restricted_value_in_prompt"] == 0
    assert safety["restricted_column_name_in_prompt"] == []
    assert "DRY RUN" in dry["report"]


def test_the_standard_run_never_asks_for_an_intent():
    calls = []

    class Spy:
        def complete_json(self, *, prompt, schema, max_tokens):
            calls.append(schema)
            return {"cannot_answer": True, "reason": "spy"}

    only = pl.StandardOnly(Spy())
    assert only.complete_json(prompt="Request: \"x\"", schema={"type": "object", "properties": {}}, max_tokens=10) == {"unsupported_request": True}
    assert calls == []
    only.complete_json(prompt="Request: \"x\"", schema=REPLY_SCHEMA, max_tokens=10)
    assert calls == [REPLY_SCHEMA]


def test_a_failed_model_call_is_an_error_not_a_refusal(data, tmp_path):
    class Broken:
        def complete_json(self, *, prompt, schema, max_tokens):
            raise ConnectionError("down")

    client = Counting(Broken())
    paths = pl.run_paths(data, tmp_path, pe.keys(pe.load(data)), client)
    answers = {r["status"] for results in paths.values() for r in results if r["family"] != "refusal"}
    assert answers == {"error"}, answers
    # A refusal question is an error too, unless the product refused it before any model call (the standard path's data-change refusal).
    for results in paths.values():
        for r in results:
            if r["family"] == "refusal" and r["status"] != "error":
                assert r["status"] == "correct_refusal" and "change the data" in r["detail"], r
    tally = pl.tally(paths["both"])
    assert tally["errors"] == tally["asks"] and tally["refused"] == 0 and tally["refusal_errors"] == tally["refusal_asks"]


def test_a_restricted_value_in_a_prompt_is_found(data):
    value = sorted(pl.restricted_values(data))[0]
    found = pl.prompt_check(["Request: " + json.dumps("about " + value)], data)
    assert found["restricted_value_in_prompt"] == 1
