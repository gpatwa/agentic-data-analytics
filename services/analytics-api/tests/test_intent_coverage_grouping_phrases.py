"""`grouping-phrases-v1` (owner, 2026-12-22), from the certified refusals P01-2 and P08-2 of the 2026-12-22 live run.

Two fixed shapes that ask only for the grouping the intent already has, accounted only when the intent groups by something: "break ... down by"
(and "breakdown"), and a closing "... how many were not" or "... or not". Each is paired with the refusals it must keep: no grouping, no "by"
after "down", and "not" anywhere but the closing complement, where it is still a filter word accounted only with a filter. The contract is the
WP-D1 synthetic star draft, marked certified in memory as a TEST FIXTURE only."""

from __future__ import annotations

import pytest
from test_intent_coverage_operators import ONT, intent, left

from app.runtime import intent_coverage as ic
from app.runtime.intent_echo import echo_problems

ITEMS = "order_items"
BY_CATEGORY = intent("gross_sales", ITEMS, group_by=[{"dimension_id": "category"}])
BY_REORDERED = intent("items_sold", ITEMS, group_by=[{"dimension_id": "reordered"}])
GROSS = intent("gross_sales", ITEMS)
ITEMS_SOLD = intent("items_sold", ITEMS)


def test_the_rule_is_versioned():
    assert ic.GROUPING_PHRASES_VERSION == "grouping-phrases-v1"


@pytest.mark.parametrize("question, reading", [
    ("Break gross sales down by menu category.", BY_CATEGORY),                    # P01-2
    ("Gross sales broken down by menu category?", BY_CATEGORY),
    ("Give me a breakdown of gross sales by menu category.", BY_CATEGORY),
    ("How many items were reorders and how many were not?", BY_REORDERED),        # P08-2
    ("How many items were reorders or not?", BY_REORDERED),
])
def test_a_grouping_phrase_is_accounted_with_its_grouping(question, reading):
    assert left(question, reading) == []
    assert echo_problems(question, reading, ONT) == []


@pytest.mark.parametrize("question, reading, still_left", [
    # no grouping in the reading: the phrase asks for one, so it is not accounted
    ("Break gross sales down by menu category.", GROSS, ["break", "down", "by", "menu", "category"]),
    ("How many items were reorders and how many were not?", ITEMS_SOLD, ["reorders", "not"]),
    # "down" with no by/into/per/across after it
    ("Break gross sales down.", GROSS, ["break", "down"]),
    # "not" as a real negation stays a filter word, accounted only with a filter
    ("How many items were not reorders?", BY_REORDERED, ["not"]),
    ("How many items were reorders, not counting cancelled ones?", BY_REORDERED, ["not", "counting", "cancelled", "ones"]),
    ("Break down gross sales by category for orders not cancelled.", BY_CATEGORY, ["break", "down", "orders", "not", "cancelled"]),
    # a closing "not" that is not "how many ... not" or "or not": groups with nothing would not appear in a grouped answer
    ("Which categories had gross sales and which did not?", BY_CATEGORY, ["not"]),
])
def test_the_refusals_it_keeps(question, reading, still_left):
    assert left(question, reading) == still_left
