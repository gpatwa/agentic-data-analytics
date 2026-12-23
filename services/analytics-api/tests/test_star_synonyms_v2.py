"""Star synonyms "menu category" and "reorder" (owner, 2026-12-22), from the 2026-12-19 live run's certified refusals P01-2 and P08-2.

Synonyms certify words only: the echo check now finds the grouping each question names, while the coverage check still accounts for every
other word, so a synonym never lets an unrelated reading through. "restaurant" for `restaurant_name` was approved only if its checks passed;
the contract's own guard refuses it (it is the `restaurants` dataset id), so it is not added. The contract is the WP-D1 synthetic star draft,
marked certified in memory as a TEST FIXTURE only."""

from __future__ import annotations

import pytest
from reference_stack import synthetic_star_contract as star
from test_intent_coverage_operators import ONT, intent, left

from app.runtime.intent_echo import echo_problems
from packages.platform_contracts.semantic import SemanticRegistryDocument

ITEMS = "order_items"
BY_CATEGORY = intent("gross_sales", ITEMS, group_by=[{"dimension_id": "category"}])
BY_REORDERED = intent("items_sold", ITEMS, group_by=[{"dimension_id": "reordered"}])
BY_CUISINE = intent("gross_sales", ITEMS, group_by=[{"dimension_id": "cuisine"}])


def test_the_new_synonyms_are_in_the_contract_and_restaurant_is_not():
    assert star.SYNONYMS["category"] == ("menu category",)
    assert star.SYNONYMS["reordered"] == ("reorder",)
    assert "restaurant_name" not in star.SYNONYMS


def test_restaurant_as_a_synonym_is_still_refused_by_the_contract_guard():
    raw = star.build().model_dump(mode="json")
    next(d for d in raw["contract"]["dimensions"] if d["id"] == "restaurant_name")["synonyms"] = ["restaurant"]
    with pytest.raises(ValueError, match="synonym_is_another_id"):
        SemanticRegistryDocument.model_validate(raw)


@pytest.mark.parametrize("question, reading, still_left", [
    ("Break gross sales down by menu category.", BY_CATEGORY, []),                    # P01-2 ("break ... down by": grouping-phrases-v1)
    ("How many items were reorders and how many were not?", BY_REORDERED, []),        # P08-2 (a closing "how many were not": grouping-phrases-v1)
    ("What are the items sold by reorder status?", BY_REORDERED, None),
])
def test_the_echo_check_now_finds_the_named_grouping(question, reading, still_left):
    assert echo_problems(question, reading, ONT) == []
    if still_left is not None:  # and coverage accounts for every other word
        assert left(question, reading) == still_left


def test_a_synonym_does_not_stand_in_for_another_grouping():
    # "menu category" names category, so a reading grouped by cuisine is still refused.
    assert echo_problems("Break gross sales down by menu category.", BY_CUISINE, ONT)
    # "menu" alone (R08, the menu's restaurant) is not the synonym.
    assert "menu" in left("What is the gross sales by the restaurant that lists each dish on its menu?", BY_CATEGORY)
    # "reorder" names reordered only when the intent groups by it.
    assert "reorders" in left("How many items were reorders and how many were not?", BY_CATEGORY)
