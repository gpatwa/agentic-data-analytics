"""WP-E7: echo false refusals found by WP-F1, fixed only where the reading matches a certified name word for word, each with its near miss.

The contract is the WP-D1 synthetic star draft, marked certified in memory as a TEST FIXTURE only (see `test_intent_coverage_operators`)."""

from __future__ import annotations

from reference_stack import synthetic_star_contract as star
from test_intent_coverage_operators import ONT, intent

from app.runtime import intent_coverage as ic
from app.runtime.intent_echo import _plain_sort_phrases, _terms, echo_problems
from app.runtime.ontology_node import field_dimensions
from packages.platform_contracts.semantic_terms import tokens


def by(*dimensions):
    return [{"dimension_id": d} for d in dimensions]


def test_a_dimension_named_order_something_is_recognised_after_by():
    assert echo_problems("What is the gross sales by order city?", intent("gross_sales", "order_items", group_by=by("order_city")), ONT) == []
    assert echo_problems("What is the gross sales for each order city?", intent("gross_sales", "order_items", group_by=by("order_city")), ONT) == []


def test_order_city_still_refused_when_the_intent_groups_by_something_else():
    problems = echo_problems("What is the gross sales by order city?", intent("gross_sales", "order_items", group_by=by("platform")), ONT)
    assert problems and any(p.startswith(("unrecognized_grouping", "question_groups_by", "grouping_not_in_question")) for p in problems)


def test_a_grouping_of_more_than_two_words_is_read_when_it_is_a_certified_name():
    reading = intent("order_value", group_by=by("city_at_order_time"))
    assert echo_problems("What is the order value per city at order time?", reading, ONT) == []
    # the near miss: the same words, but the intent groups by today's city
    assert echo_problems("What is the order value per city at order time?", intent("order_value", group_by=by("order_city")), ONT)


def test_the_ranking_metric_named_with_order_is_the_ordering_for_a_rank():
    reading = intent("order_count", group_by=by("country", "platform"),
                     analysis={"operator": "rank", "metric_id": "order_count", "partition_dimension_id": "country"})
    assert echo_problems("Within each country, how do the platforms rank by number of orders?", reading, ONT) == []


def _sorted(metric, direction="desc", limit=5, metrics_extra=()):
    return intent(metric, group_by=by("restaurant_name"), sort=[{"target_kind": "metric", "target_id": metric, "direction": direction}], limit=limit)


# Owner decision 2026-12-22: a plain sort ("by order value") is the ordering, not an unknown grouping, under a narrow rule. The accepted case and the
# refusals below are a pair; the refusals keep what the old guard test protected.
def test_a_plain_sort_by_its_own_metric_is_the_ordering_not_an_unknown_grouping():
    """P09-2 with its real reading: one sort, on the metric returned, descending for "top", limit 5."""
    assert echo_problems("Top 5 restaurant names by order value?", _sorted("order_value"), ONT) == []


def test_a_plain_sort_by_a_metric_is_still_an_unknown_grouping_outside_the_narrow_rule():
    """The refusal side of the pair: each case breaks one condition of the narrow rule, so "by <metric>" stays an unknown grouping."""
    sort_desc = [{"target_kind": "metric", "target_id": "order_value", "direction": "desc"}]
    refused = "unrecognized_grouping:value"
    # no sort at all
    assert refused in echo_problems("How many orders by order value?", intent("order_value"), ONT)
    # the sort is on a different metric
    other = intent("order_value", group_by=by("restaurant_name"), limit=5, metrics=[{"metric_id": "order_value"}, {"metric_id": "order_count"}],
                   sort=[{"target_kind": "metric", "target_id": "order_count", "direction": "desc"}])
    assert refused in echo_problems("Top 5 restaurant names by order value?", other, ONT)
    # direction mismatch: "lowest" read as descending
    assert refused in echo_problems("Lowest 5 restaurant names by order value?", _sorted("order_value", "desc"), ONT)
    assert echo_problems("Lowest 5 restaurant names by order value?", _sorted("order_value", "asc"), ONT) == []  # the matching direction is accepted
    # two sorts
    two = intent("order_value", group_by=by("restaurant_name"), limit=5,
                 sort=sort_desc + [{"target_kind": "dimension", "target_id": "restaurant_name", "direction": "asc"}])
    assert refused in echo_problems("Top 5 restaurant names by order value?", two, ONT)
    # no top or sort word and the default limit
    assert refused in echo_problems("Restaurant names by order value?", _sorted("order_value", limit=100), ONT)


def test_a_phrase_that_is_also_a_dimension_name_is_never_the_ordering():
    """Condition 6. No certified dimension shares a name with a metric in this contract, so the rule is checked on its own: a metric name that a dimension
    also carries gives no ordering phrase; and a real dimension after "by" is still a grouping the intent must have."""
    reading = _sorted("order_value")
    tokens_ = tokens("Top 5 restaurant names by order value?")
    terms = _terms(ONT)
    assert _plain_sort_phrases(tokens_, reading, terms, set()) == terms["order_value"]
    assert _plain_sort_phrases(tokens_, reading, terms, {"order value"}) == set()
    problems = echo_problems("Top 5 order value by cuisine?", _sorted("order_value"), ONT)
    assert "question_groups_by:cuisine_but_intent_does_not" in problems


def test_a_filter_is_accounted_by_its_dimension_name_too():
    question = "What is the gross sales by cuisine for the app platform?"
    reading = intent("gross_sales", "order_items", group_by=by("cuisine"), filters=[{"field_id": "orders.platform", "operator": "equals", "values": ["app"]}])
    fields = field_dimensions(star.build().contract)
    words = tokens(question)
    assert [words[i] for i in ic.unaccounted_positions(question, reading, ONT)] == ["platform"]  # without the map: as before
    assert ic.unaccounted_positions(question, reading, ONT, field_dimensions=fields) == []
    near = "What is the gross sales by cuisine for the app order city?"  # a different dimension's name is never accounted by the filter
    assert "city" in [tokens(near)[i] for i in ic.unaccounted_positions(near, reading, ONT, field_dimensions=fields)]
