"""WP-E7: an analysis operator's words are accounted only when the intent uses what they ask for (`operator-words-v2`).

The WP-F1 coverage-word probes found three questions answered on the certified path with a constraint dropped: "between March and June" with no time
range, "total" answered as a running total, and "for each platform" with a rank that has no partition. Each case here pairs the refused reading with
the right one, which is still accepted. The contract is the WP-D1 synthetic star draft, marked certified in memory as a TEST FIXTURE only."""

from __future__ import annotations

import pytest
from reference_stack import synthetic_star_contract as star

from app.context.registry_context import context_from_contract
from app.runtime import intent_coverage as ic
from packages.platform_contracts.analytics_intent import AnalyticalIntent
from packages.platform_contracts.semantic import SemanticRegistryDocument
from packages.platform_contracts.semantic_terms import tokens


def _ontology():
    raw = star.build().model_dump(mode="json")
    raw["lifecycle"] = "certified"
    for metric in raw["contract"]["metrics"]:
        metric["certification"] = "certified"
    document = SemanticRegistryDocument.model_validate(raw)
    return context_from_contract(document)[1], document.contract.contract_version


ONT, VERSION = _ontology()
MONTH = {"dimension_id": "order_date", "time_granularity": "month"}


def intent(metric, dataset="orders", **kw):
    return AnalyticalIntent.model_validate({"query_id": "q", "tenant_id": "t", "dataset_id": dataset, "metrics": [{"metric_id": metric}],
                                            "semantic_contract": {"contract_id": "food-delivery-star", "contract_version": VERSION}, "limit": 1000, **kw})


def left(question, reading):
    words = tokens(question)
    return [words[i] for i in ic.unaccounted_positions(question, reading, ONT)]


RUNNING = intent("order_value", group_by=[MONTH], analysis={"operator": "running_total", "metric_id": "order_value", "order_dimension_id": "order_date"})
CHANGE = intent("order_value", group_by=[MONTH], analysis={"operator": "change_vs_previous", "metric_id": "order_value", "order_dimension_id": "order_date"})
SHARE = intent("order_value", group_by=[{"dimension_id": "platform"}], analysis={"operator": "share_of_total", "metric_id": "order_value"})


def rank(partition=None):
    analysis = {"operator": "rank", "metric_id": "gross_sales", **({"partition_dimension_id": partition} if partition else {})}
    return intent("gross_sales", "order_items", group_by=[{"dimension_id": "order_city"}, {"dimension_id": "platform"}], analysis=analysis)


def test_the_version_moved_on():
    assert ic.OPERATOR_WORDS_VERSION == "operator-words-v3"  # v3 (2026-12-21): test_intent_coverage_phrasing.py


# ---- W3: "total" is not a running total (nor a share) unless the question says so ----------------------------------------------------------------


def test_a_bare_total_does_not_license_a_running_total():
    assert left("What is the total order value by month?", RUNNING) == ["total"]


@pytest.mark.parametrize("question", ["What is the running total of order value by month?", "Show the cumulative order value month by month.",
                                      "What is the total order value so far by month?"])
def test_a_running_total_asked_for_is_still_accounted(question):
    assert left(question, RUNNING) == []


def test_a_bare_total_does_not_license_a_share():
    assert left("What is the total order value by platform?", SHARE) == ["total"]
    assert left("What is each platform's share of the total order value?", SHARE) == []


# ---- W2: calendar names and "between" need a time range or the compared periods ---------------------------------------------------------------------


def test_between_two_months_needs_a_time_range():
    assert left("What is the change in order value from the previous month between March and June?", CHANGE) == ["between", "march", "june"]
    assert left("What is the change in order value from the previous month?", CHANGE) == []


def test_a_change_question_keeps_month_over_month_but_not_over_a_number():
    assert left("How did order value change month over month?", CHANGE) == []
    assert left("What is the change in order value from the previous month for orders over 100?", CHANGE) == ["orders", "over", "100"]


def test_compare_snapshots_accounts_only_its_own_months():
    compare = intent("order_count", group_by=[{"dimension_id": "order_city"}, MONTH], analysis={
        "operator": "compare_snapshots", "metric_id": "order_count", "order_dimension_id": "order_date",
        "first_period": "2025-01-01T00:00:00", "second_period": "2025-12-01T00:00:00"})
    assert left("Compare the number of orders for every order city between the months January 2025 and December 2025.", compare) == []
    assert left("Compare the number of orders for every order city between the months March 2025 and December 2025.", compare) == ["march"]
    # "new" selects the added cities; the operator returns every city with a status, so the word is not accounted (WP-F1 W1, without its "with")
    assert left("Which order cities are new in December 2025 compared to January 2025?", compare) == ["new"]


# ---- W4: "for each / within / in each / per <dimension>" needs that dimension as the partition --------------------------------------------------


@pytest.mark.parametrize("question", ["Rank the order cities by gross sales for each platform.", "Rank the order cities by gross sales within each platform.",
                                      "Rank the order cities by gross sales per platform.", "In each platform, rank the order cities by gross sales."])
def test_a_partition_phrase_the_rank_does_not_partition_by_is_refused(question):
    assert "platform" in left(question, rank())
    assert "platform" in left(question, rank("order_city"))  # partitioned, but by the other dimension
    assert left(question, rank("platform")) == []


def test_one_grouping_has_no_partition_to_miss():
    one = intent("gross_sales", "order_items", group_by=[{"dimension_id": "platform"}], analysis={"operator": "rank", "metric_id": "gross_sales"})
    assert left("Rank gross sales for each platform.", one) == []


def test_a_grouping_named_without_a_partition_phrase_is_unchanged():
    assert left("Rank the order cities and platforms by gross sales.", rank()) == []
