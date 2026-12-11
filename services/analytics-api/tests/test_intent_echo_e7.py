"""WP-E7: echo false refusals found by WP-F1, fixed only where the reading matches a certified name word for word, each with its near miss.

The contract is the WP-D1 synthetic star draft, marked certified in memory as a TEST FIXTURE only (see `test_intent_coverage_operators`)."""

from __future__ import annotations

from reference_stack import synthetic_star_contract as star
from test_intent_coverage_operators import ONT, intent

from app.runtime import intent_coverage as ic
from app.runtime.intent_echo import echo_problems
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


def test_a_plain_sort_by_a_metric_is_still_an_unknown_grouping():
    """Unchanged (a guard): without a rank or top-N operator, "by order value" is not read as the ordering."""
    reading = intent("order_value", group_by=by("restaurant_name"), sort=[{"target_kind": "metric", "target_id": "order_value", "direction": "desc"}],
                     limit=5)
    assert "unrecognized_grouping:value" in echo_problems("Top 5 restaurant names by order value?", reading, ONT)


def test_a_filter_is_accounted_by_its_dimension_name_too():
    question = "What is the gross sales by cuisine for the app platform?"
    reading = intent("gross_sales", "order_items", group_by=by("cuisine"), filters=[{"field_id": "orders.platform", "operator": "equals", "values": ["app"]}])
    fields = field_dimensions(star.build().contract)
    words = tokens(question)
    assert [words[i] for i in ic.unaccounted_positions(question, reading, ONT)] == ["platform"]  # without the map: as before
    assert ic.unaccounted_positions(question, reading, ONT, field_dimensions=fields) == []
    near = "What is the gross sales by cuisine for the app order city?"  # a different dimension's name is never accounted by the filter
    assert "city" in [tokens(near)[i] for i in ic.unaccounted_positions(near, reading, ONT, field_dimensions=fields)]
