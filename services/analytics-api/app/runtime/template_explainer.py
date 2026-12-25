"""A deterministic explainer for the pilot: grounded sentences from the result's first row, no second model call.

When every row is in the fact sheet it names the row with the highest value, so it agrees with the headline; if rows were
cut off it says "first row", never "top", because row 0 is then not known to be the highest.
Every number it writes is a cell of the result and is cited, so the explanation grounding check always passes or degrades to
evidence-only; it costs nothing per answer. A model-written explainer can replace it later.
"""

from __future__ import annotations


def _grouped(text: str) -> str:
    """Thousands separators for display; the digits are unchanged, so the grounding check still matches the cell."""
    sign = "-" if text.startswith("-") else ""
    whole, dot, frac = text.lstrip("-").partition(".")
    return f"{sign}{int(whole):,}{dot}{frac}" if whole.isdigit() else text


def _number(text: str) -> float | None:
    try:
        return float(text)
    except ValueError:
        return None


def pick_row(sheet) -> tuple[int, bool]:
    """The row to describe and whether it is the highest: the largest value when all rows are known, else row 0."""
    rows = []
    while sheet.get(f"cell:r{len(rows)}c0") is not None:
        rows.append(len(rows))
    values = [(_number(sheet.get(f"cell:r{r}c1").value) if sheet.get(f"cell:r{r}c1") else None) for r in rows]
    if len(rows) > 1 and not sheet.truncated_rows and all(v is not None for v in values):
        return max(rows, key=lambda r: values[r]), True
    return 0, False


def template_explainer(sheet, violations):
    from app.execution import DraftClaim

    if sheet.get("cell:r0c0") is None:
        raise LookupError("no rows to explain")
    row, highest = pick_row(sheet)
    first, second = sheet.get(f"cell:r{row}c0"), sheet.get(f"cell:r{row}c1")
    metric = next((fact.fact_id for fact in sheet.facts if fact.fact_id.startswith("metric:")), None)
    cites = (f"cell:r{row}c0",) + ((f"cell:r{row}c1",) if second is not None else ()) + ((metric,) if metric else ())
    if second is None:
        return [DraftClaim(f"The total is {_grouped(first.value)}.", cites)]
    lead = "The highest is" if highest else "The first row is"
    return [DraftClaim(f"{lead} {first.value} with {_grouped(second.value)}.", cites)]
