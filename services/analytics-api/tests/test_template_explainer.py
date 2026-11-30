"""The pilot's template explainer must not call a row "top" when nothing sorted the result."""

from __future__ import annotations

from app.execution.explanation import Fact, FactSheet
from app.runtime.template_explainer import template_explainer


def _sheet(*cells: str) -> FactSheet:
    facts = [Fact(f"cell:r0c{i}", "cell", value) for i, value in enumerate(cells)]
    facts.append(Fact("metric:orders.net_revenue", "metric", "orders.net_revenue"))
    return FactSheet("fp", "contract", tuple(facts), False)


def test_two_columns_name_the_first_row_and_never_call_it_the_top_result():
    (claim,) = template_explainer(_sheet("Germany", "431262.461"), ())
    assert claim.text == "The first row is Germany with 431262.461."
    assert "top" not in claim.text.lower()
    assert set(claim.cites) == {"cell:r0c0", "cell:r0c1", "metric:orders.net_revenue"}


def test_a_single_value_is_still_the_total():
    (claim,) = template_explainer(_sheet("20813918.428"), ())
    assert claim.text == "The total is 20813918.428."
