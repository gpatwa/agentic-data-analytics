"""The pilot's template explainer must not call a row "top" when nothing sorted the result."""

from __future__ import annotations

from app.execution.explanation import Fact, FactSheet
from app.runtime.template_explainer import template_explainer


def _sheet(*cells, truncated: bool = False) -> FactSheet:
    rows = [cells] if cells and isinstance(cells[0], str) else cells
    facts = [Fact(f"cell:r{r}c{i}", "cell", value) for r, row in enumerate(rows) for i, value in enumerate(row)]
    facts.append(Fact("metric:orders.net_revenue", "metric", "orders.net_revenue"))
    return FactSheet("fp", "contract", tuple(facts), truncated)


def test_two_columns_name_the_first_row_and_never_call_it_the_top_result():
    (claim,) = template_explainer(_sheet("Germany", "431262.461"), ())
    assert claim.text == "The first row is Germany with 431,262.461."
    assert "top" not in claim.text.lower()
    assert set(claim.cites) == {"cell:r0c0", "cell:r0c1", "metric:orders.net_revenue"}


def test_a_single_value_is_still_the_total():
    (claim,) = template_explainer(_sheet("20813918.428"), ())
    assert claim.text == "The total is 20,813,918.428."


def test_with_every_row_known_it_names_the_highest_not_row_zero():
    (claim,) = template_explainer(_sheet(("Germany", "431262.461"), ("United Kingdom", "17712301.64")), ())
    assert claim.text == "The highest is United Kingdom with 17,712,301.64."
    assert set(claim.cites) == {"cell:r1c0", "cell:r1c1", "metric:orders.net_revenue"}


def test_truncated_rows_keep_the_first_row_wording():
    (claim,) = template_explainer(_sheet(("Germany", "4"), ("France", "9"), truncated=True), ())
    assert claim.text == "The first row is Germany with 4."
