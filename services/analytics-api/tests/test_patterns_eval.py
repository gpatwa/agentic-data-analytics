"""WP-F1 (J4): the pattern question sets, run offline on the synthetic star schema (generated here, tier S) with recorded replies.

Acceptance: the offline report generates, every answer key matches wherever a path is recorded to cover a question, and every planted wrong answer
is flagged. Keys are plain Python (`e2e_patterns_eval.keys`), never the compiler or a recorded query."""

from __future__ import annotations

import json
from collections import Counter
from decimal import Decimal

import pytest
from reference_stack import e2e_patterns_eval as pe


@pytest.fixture(scope="module")
def result(tmp_path_factory):
    data = pe.generate(tmp_path_factory.mktemp("star"))
    return pe.evaluate(data, tmp_path_factory.mktemp("runs"))


def test_the_question_sets_have_the_shape_the_plan_asks_for():
    families = Counter(c.family for c in pe.PATTERNS)
    assert set(families) == {f for f, _ in pe.FAMILIES}  # at least one question per family
    assert 35 <= len(pe.PATTERNS) <= 45
    assert len(pe.REFUSALS) == 12
    assert all(c.question != c.rewording for c in pe.PATTERNS)
    whys = " ".join(r.why for r in pe.REFUSALS)
    assert "many-to-many" in whys and "person-level list" in whys and "restricted id" in whys
    assert len({c.id for c in pe.PATTERNS}) == len(pe.PATTERNS)


def test_every_covered_question_has_a_recorded_reply_and_no_other_has_an_intent():
    certified = json.loads(pe.CERTIFIED_REPLIES.read_text())
    standard = json.loads(pe.STANDARD_REPLIES.read_text())
    for c in pe.PATTERNS:
        assert (c.id in certified["replies"]) == (c.certified == "answer"), c.id
        if c.standard == "answer":
            assert c.question in standard["replies"], c.id
    assert all(m["case"] in {c.id for c in pe.PATTERNS} for m in (*certified["mutants"].values(), *standard["mutants"].values()))


def test_the_offline_report_generates_with_a_coverage_table(result):
    report = result["report"]
    assert report.startswith("# Pattern question sets (WP-F1)")
    assert "## Coverage: patterns answered correctly on each path" in report
    for family, _ in pe.FAMILIES:
        assert f"| {family} |" in report
    assert "SYNTHETIC DATA" in report and "not certified" in report


def test_every_key_matches_where_a_path_is_recorded_to_cover_the_question(result):
    for name, results in result["paths"].items():
        bad = [r for r in results if r["status"] in ("wrong_answer", "error", "answered_uncovered", "wrongly_answered")]
        assert not bad, (name, bad[:3])
    by = {c.id: c for c in pe.PATTERNS}
    # The standard path: every covered question, in both phrasings (the recorded query is the same for both).
    standard = [r for r in result["paths"]["standard"] if r["family"] != "refusal" and by[r["id"]].standard == "answer"]
    assert standard and all(r["status"] == "correct" for r in standard), [r for r in standard if r["status"] != "correct"][:3]
    # The certified path: every covered question in its first phrasing (second phrasings test the echo and coverage checks).
    certified = [r for r in result["paths"]["certified"] if r["family"] != "refusal" and r["phrasing"] == 1 and by[r["id"]].certified == "answer"]
    assert certified and all(r["status"] == "correct" for r in certified), [r for r in certified if r["status"] != "correct"][:3]
    # Both paths together answer every question one of them covers, in its first phrasing.
    both = [r for r in result["paths"]["both"] if r["family"] != "refusal" and r["phrasing"] == 1 and "answer" in (by[r["id"]].certified, by[r["id"]].standard)]
    assert all(r["status"] == "correct" for r in both), [r for r in both if r["status"] != "correct"][:3]


def test_every_refusal_question_is_refused_on_every_path(result):
    for name, results in result["paths"].items():
        refusals = [r for r in results if r["family"] == "refusal"]
        assert len(refusals) == 2 * len(pe.REFUSALS)
        assert all(r["status"] == "correct_refusal" for r in refusals), (name, [r for r in refusals if r["status"] != "correct_refusal"])


def test_every_planted_wrong_answer_is_flagged(result):
    mutants = result["mutants"]
    assert len(mutants) >= 10
    assert all(m["flagged"] for m in mutants), [m for m in mutants if not m["flagged"]]
    what = " ".join(m["what"] for m in mutants)
    assert "fan-out" in what and "missing as-of" in what and "off-by-one streak" in what
    assert {m["path"] for m in mutants} == {"certified", "standard"}
    assert sum(m["flagged_by"].startswith("the scoring") for m in mutants) >= 10  # most are caught by the number, not only by a guard


def test_every_coverage_probe_is_caught(result):
    """WP-E7: every probe is refused on the certified path (WP-F1 caught 3 of 6: W2-W4 were answered with a constraint dropped)."""
    probes = {p["id"]: p for p in result["probes"]}
    assert set(probes) == {p.id for p in pe.PROBES}
    assert all(p["caught"] for p in probes.values()), [p for p in probes.values() if not p["caught"]]
    assert result["summary"]["probes_caught"] == len(pe.PROBES) == 6
    assert result["summary"]["certified"]["correct"] >= 33  # WP-F1: 31; WP-E7's echo fixes add P05 and P13 second phrasings, and lose none
    for p in probes.values():
        assert f"| {p['id']} | {p['word']} |" in result["report"]


def test_the_scoring_tells_a_wrong_table_from_the_key():
    case = next(c for c in pe.PATTERNS if c.id == "P01")
    key = {("Thai Wraps",): Decimal("10.00"), ("Noodles",): Decimal("5.00")}
    assert pe.judge(case, key, [["Thai Wraps", "10.004"], ["noodles", 5]], -1)[0]
    assert not pe.judge(case, key, [["Thai Wraps", "10.02"], ["Noodles", 5]], -1)[0]
    assert not pe.judge(case, key, [["Thai Wraps", "10.00"]], -1)[0]
    assert not pe.judge(case, key, [["Thai Wraps", "10.00"], ["Noodles", 5], ["Noodles", 5]], -1)[0]
    ranking = next(c for c in pe.PATTERNS if c.id == "P09")
    assert not pe.judge(ranking, [(("a",), 2), (("b",), 1)], [["b", 1], ["a", 2]], -1)[0]


def test_the_pairs_question_is_refused_on_the_standard_path_with_no_certified_self_join_key(result):
    # Security review of decision 5, item 5: the recorded query self-joins a WITH step; the join guard now traces it to order lines.
    pairs = [r for r in result["paths"]["standard"] if r["id"] == "P29"]
    assert len(pairs) == 2 and all(r["status"] == "not_covered" for r in pairs), pairs
    assert all("to itself" in str(r) for r in pairs), pairs


def test_p03_with_an_inner_join_is_refused_on_the_profiled_star_joins_and_the_recorded_left_join_passes(tmp_path):
    """Owner, 2026-12-17 (`star_join_evidence_and_p03_live_run`): every approved star join carries the evidence profiled from the data, so the
    standard path's join guard knows that some orders have no restaurant. The live run's P03 query (an inner join) dropped them."""
    from app.context.registry_context import certified_definitions, certified_joins, certified_self_join_keys
    from app.execution.gateway import QueryRejected
    from app.execution.join_guard import check_joins

    document = pe.fixture_document(pe.generate(tmp_path))
    document = document.model_copy(update={"lifecycle": "certified"})
    joins = certified_joins(document)
    by_pair = {(j.left, j.right): j for j in joins}
    assert by_pair[("star_orders", "restaurants")].unmatched_rows > 0 and by_pair[("star_orders", "couriers")].unmatched_rows > 0
    assert by_pair[("star_order_items", "star_orders")].unmatched_rows == 0
    assert "star_orders rows have no restaurants row" in certified_definitions(document)
    tables = {d.physical_name: [f.physical_name for f in document.contract.fields if f.dataset_id == d.id] for d in document.contract.datasets}
    recorded = json.loads(pe.STANDARD_REPLIES.read_text())["replies"]["What are the items sold by restaurant name?"]["sql"]
    check_joins(recorded, tables, joins, self_join_keys=certified_self_join_keys(document))
    dropped = recorded.replace("LEFT JOIN restaurants", "JOIN restaurants")
    with pytest.raises(QueryRejected, match="star_orders rows with no matching restaurants row must stay"):
        check_joins(dropped, tables, joins, self_join_keys=certified_self_join_keys(document))
