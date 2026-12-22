"""`operator-words-v3` and `v4` (owner, 2026-12-21), from the certified refusals of the 2026-12-19 live run.

Each reading below is the one the live model returned for a pattern question's second phrasing; the questions were refused although the reading was
right. Each change is paired with the refusals it must keep: a phrase counts only with its operator (and a share's signal word), a number word only
where its digit would. The contract is the WP-D1 synthetic star draft, marked certified in
memory as a TEST FIXTURE only."""

from __future__ import annotations

import pytest
from test_intent_coverage_operators import CHANGE, ONT, SHARE, intent, left, rank

from app.runtime.intent_echo import echo_problems

ITEMS = "order_items"
CITY_TOP2 = intent("gross_sales", ITEMS, group_by=[{"dimension_id": "order_city"}, {"dimension_id": "category"}],
                   analysis={"operator": "top_n_within", "metric_id": "gross_sales", "partition_dimension_id": "order_city", "n": 2, "direction": "desc"})
CUISINE_RANK = intent("gross_sales", ITEMS, group_by=[{"dimension_id": "cuisine"}], analysis={"operator": "rank", "metric_id": "gross_sales",
                                                                                           "direction": "desc"})
CUISINE_SHARE = intent("gross_sales", ITEMS, group_by=[{"dimension_id": "cuisine"}, {"dimension_id": "category"}],
                       analysis={"operator": "share_of_total", "metric_id": "gross_sales", "partition_dimension_id": "cuisine"})
PLATFORM_CHANGE = intent("order_count", group_by=[{"dimension_id": "platform"}, {"dimension_id": "order_date", "time_granularity": "month"}],
                         analysis={"operator": "change_vs_previous", "metric_id": "order_count", "order_dimension_id": "order_date"})


@pytest.mark.parametrize("question, reading", [
    ("What percentage of order value comes from each platform?", SHARE),                                                 # P14-2
    ("Within each cuisine, what proportion of gross sales does each category make up?", CUISINE_SHARE),                  # P15-2
    ("For each platform, how much did the number of orders change against the month before?", PLATFORM_CHANGE),          # P20-2
    ("What position does each cuisine hold when ranked by gross sales?", CUISINE_RANK),                                  # P12-2
])
def test_the_live_readings_now_pass_both_checks(question, reading):
    assert left(question, reading) == []
    assert echo_problems(question, reading, ONT) == []


def test_a_number_word_counts_for_the_operators_n_and_best_selling_for_its_top_n():
    question = "In each order city, what are the two best-selling categories by gross sales?"                             # P10-2
    assert left(question, CITY_TOP2) == []
    assert echo_problems(question, CITY_TOP2, ONT) == []


def _directed(reading, direction):
    return intent("gross_sales", ITEMS, group_by=reading.model_dump()["group_by"],
                  analysis={**reading.model_dump()["analysis"], "direction": direction})


@pytest.mark.parametrize("question, reading", [
    ("What are the best-selling cuisines by gross sales?", CUISINE_RANK),
    ("Rank the top selling cuisines by gross sales.", CUISINE_RANK),
    ("Rank the cuisines by gross sales, best selling first.", _directed(CUISINE_RANK, None)),                             # no direction is desc
    ("In each order city, what are the two worst-selling categories by gross sales?", _directed(CITY_TOP2, "asc")),
])
def test_selling_counts_with_a_rank_or_top_n_of_the_same_direction(question, reading):
    assert left(question, reading) == []


@pytest.mark.parametrize("question, reading", [
    # no rank or top-N: no operator, a plain sort with a limit, another operator
    ("What are the best-selling cuisines by gross sales?", intent("gross_sales", ITEMS, group_by=[{"dimension_id": "cuisine"}])),
    ("What are the top two best-selling cuisines by gross sales?",
     intent("gross_sales", ITEMS, group_by=[{"dimension_id": "cuisine"}],
            sort=[{"target_kind": "metric", "target_id": "gross_sales", "direction": "desc"}], limit=2)),
    ("What share of gross sales do the best-selling categories in each cuisine have?", CUISINE_SHARE),
    # "selling" without "best", "top" or "worst" next to it
    ("In each order city, what are the two selling categories by gross sales?", CITY_TOP2),
    ("What are the selling categories by gross sales?", CUISINE_RANK),
    ("What are the best categories selling in each order city by gross sales?", CITY_TOP2),
    # the other direction
    ("In each order city, what are the two worst-selling categories by gross sales?", CITY_TOP2),
    ("In each order city, what are the two best-selling categories by gross sales?", _directed(CITY_TOP2, "asc")),
    ("What are the top-selling cuisines by gross sales?", _directed(CUISINE_RANK, "asc")),
])
def test_selling_stays_refused_otherwise(question, reading):
    assert "selling" in left(question, reading)


def test_a_number_word_counts_only_where_its_digit_would():
    three = intent("gross_sales", ITEMS, group_by=CITY_TOP2.model_dump()["group_by"],
                   analysis={**CITY_TOP2.model_dump()["analysis"], "n": 3})
    assert "two" in left("In each order city, what are the two top categories by gross sales?", three)
    assert left("What are the top two cuisines by gross sales?",
                intent("gross_sales", ITEMS, group_by=[{"dimension_id": "cuisine"}],
                       sort=[{"target_kind": "metric", "target_id": "gross_sales", "direction": "desc"}], limit=2)) == []
    assert "two" in left("What are the top two cuisines by gross sales?",
                         intent("gross_sales", ITEMS, group_by=[{"dimension_id": "cuisine"}],
                                sort=[{"target_kind": "metric", "target_id": "gross_sales", "direction": "desc"}], limit=3))
    assert "two" in left("What is the order value of two platforms?", intent("order_value", group_by=[{"dimension_id": "platform"}]))


@pytest.mark.parametrize("question, reading, kept", [
    # the share phrases need the share operator and a share word
    ("How much order value comes from each platform?", SHARE, ["comes"]),
    ("How much order value comes from each platform?", intent("order_value", group_by=[{"dimension_id": "platform"}]), ["comes", "from"]),
    ("What does each platform make up in order value?", intent("order_value", group_by=[{"dimension_id": "platform"}]), ["make", "up"]),
    # "against" only with a change vs the previous period
    ("What is the order value by month against the plan?", intent("order_value", group_by=[{"dimension_id": "order_date",
                                                                                          "time_granularity": "month"}]), ["against", "plan"]),
    ("What is the order value by month against the plan?", CHANGE, ["plan"]),
    # "hold" and "when ranked" only with a rank
    ("What position does each cuisine hold when ranked by gross sales?", intent("gross_sales", ITEMS, group_by=[{"dimension_id": "cuisine"}]),
     ["position", "hold", "when", "ranked"]),
    ("When did each order city hold its gross sales by platform?", rank(), ["when"]),  # "when" alone is not "when ranked"
])
def test_each_phrase_counts_only_with_its_operator(question, reading, kept):
    words = left(question, reading)
    assert all(word in words for word in kept), words


CUISINE_SALES = intent("gross_sales", ITEMS, group_by=[{"dimension_id": "cuisine"}])


def test_bring_in_is_neutral():
    question = "How much gross sales did each cuisine bring in?"                                                        # P02-2
    assert left(question, CUISINE_SALES) == []
    assert echo_problems(question, CUISINE_SALES, ONT) == []


def test_bring_alone_is_not_neutral():
    assert left("What did each cuisine bring?", CUISINE_SALES) == ["bring"]


def test_bring_in_does_not_stand_in_for_a_metric():
    question = "How much did each cuisine bring in?"
    assert echo_problems(question, CUISINE_SALES, ONT) != []
