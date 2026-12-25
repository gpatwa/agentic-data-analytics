"""Known values: profiled at certification, shown to the model, matched after case and whitespace are normalised, and a value that is not there is refused as "not found"."""

from __future__ import annotations

import json
from decimal import Decimal

import duckdb
import pytest
from pydantic import ValidationError
from reference_stack import e2e_duckdb as e
from reference_stack import e2e_online_retail as retail
from reference_stack import value_lists as vl

from packages.platform_contracts.semantic import SemanticField, SemanticRegistryDocument


@pytest.fixture(scope="module")
def data(tmp_path_factory):
    out = tmp_path_factory.mktemp("kv")
    duckdb.connect().execute(f"""COPY (SELECT i AS row_id, 'INV' || (i % 40) AS invoice_no, 'S' || i AS stock_code,
        CASE WHEN i % 4 = 0 THEN 'Blue Mug' WHEN i % 4 = 1 THEN 'Blue  Mug' ELSE 'Red Mug' END AS description, 3 AS quantity,
        TIMESTAMP '2010-12-01' + INTERVAL (i * 7) HOUR AS invoice_ts, CAST(2.5 AS DECIMAL(12,4)) AS unit_price, 'C' || (i % 12) AS customer_id,
        CASE i % 3 WHEN 0 THEN 'United Kingdom' WHEN 1 THEN 'Germany' ELSE 'France' END AS country,
        CAST(7.5 AS DECIMAL(16,4)) AS line_amount, false AS is_cancellation, 'sheet' AS source_sheet FROM range(1, 201) r(i))
        TO '{(out / "online_retail_ii.parquet").as_posix()}' (FORMAT PARQUET)""")
    return out


def field(**kw):
    return SemanticField(id="d.x", dataset_id="d", physical_name="x", data_type="string", **kw)


def test_known_values_default_to_none_and_an_empty_list_leaves_the_dump_unchanged():
    f = field()
    assert f.known_values == [] and "known_values" not in json.loads(f.model_dump_json())  # a contract without them hashes as before
    assert json.loads(field(known_values=["A", "B"]).model_dump_json())["known_values"] == ["A", "B"]


def test_two_spellings_of_one_value_a_restricted_field_and_a_non_text_field_cannot_carry_a_list():
    with pytest.raises(ValidationError, match="known_values_collide"):
        field(known_values=["Pizza", "pizza"])
    with pytest.raises(ValidationError, match="known_values_collide"):
        field(known_values=["Salads", "Salads "])
    with pytest.raises(ValidationError, match="restricted_field_has_values"):
        field(known_values=["x"], classification="restricted")
    with pytest.raises(ValidationError, match="known_values_are_text_only"):
        SemanticField(id="d.n", dataset_id="d", physical_name="n", data_type="integer", known_values=["1"])
    with pytest.raises(ValidationError):
        field(known_values=["x"] * 51)


def test_the_profile_lists_a_clean_field_and_names_the_dirty_one_instead_of_listing_it(data):
    ds = retail.build(data, 2)
    lists, evidence = vl.profile(ds.document, ds.sources)
    assert lists["lines.country"] == ["France", "Germany", "United Kingdom"] and evidence["lines.country"]["listed"] is True
    assert evidence["lines.description"]["listed"] is False and "differ only by case or whitespace" in evidence["lines.description"]["reason"]
    assert "lines.customer_id" not in evidence or evidence["lines.customer_id"]["listed"] is False  # a restricted field is never listed


def test_the_vocabulary_shows_the_stored_spelling_and_hides_nothing_else(data):
    from app.context.registry_context import certified_vocabulary

    ds = retail.build(data, 2)
    doc, _ = vl.with_known_values(ds.document, ds.sources)
    certified = SemanticRegistryDocument.model_validate({**doc.model_dump(mode="json"), "lifecycle": "certified"})
    shown = json.loads(certified_vocabulary(certified))["filterable_fields"]
    assert next(f for f in shown if f["field_id"] == "lines.country")["known_values"] == ["France", "Germany", "United Kingdom"]
    assert "known_values" not in next(f for f in shown if f["field_id"] == "lines.invoice_no")


def intent(metric, version="fixture-2", **kw):
    return {"dataset_id": "lines", "metrics": [{"metric_id": metric}], "semantic_contract": {"contract_id": "online-retail-ii", "contract_version": version}, **kw}


def with_values(data):
    ds = retail.build(data, 2)
    doc, _ = vl.with_known_values(ds.document, ds.sources)
    return e.Dataset(ds.name, doc, ds.sources, ds.cases, ds.certified_by_owner, ds.note, ds.tolerance)


def ask(ds, requested, *, case="R09"):
    reply = intent("sales_amount", filters=[{"field_id": "lines.country", "operator": "equals", "values": [requested]}])
    env = e.Env(ds, __import__("pathlib").Path(__import__("tempfile").mkdtemp()), {case: reply}, cost_cap=1e9, confirm="habitual")
    return env.ask(next(c for c in ds.cases if c.id == case))["outcome"]


def test_a_requested_value_is_matched_after_case_and_whitespace_and_answered_with_the_stored_value(data):
    ds = with_values(data)
    want = duckdb.connect().execute(f"SELECT SUM(line_amount) FROM read_parquet('{(data / 'online_retail_ii.parquet').as_posix()}') WHERE country = 'Germany' AND NOT is_cancellation").fetchone()[0]
    for spelling in ("Germany", "germany", "GERMANY", "  germany "):
        out = ask(ds, spelling)
        assert out["outcome"] == "answer" and Decimal(out["result"]["rows"][0][0]) == Decimal(str(want)), spelling


def test_a_value_the_field_does_not_hold_is_refused_as_not_found_not_answered_with_zero(data):
    out = ask(with_values(data), "Atlantis")
    assert out["outcome"] == "refuse" and "known values" in out["explanation"] and "zero" in out["explanation"]
    assert ask(retail.build(data, 2), "Atlantis")["outcome"] == "answer"  # without a list the behaviour is as before: an answer with no rows matched (flagged by the empty-match note)


def test_fuzzy_is_never_applied(data):
    assert ask(with_values(data), "United Kingdo")["outcome"] == "refuse"  # a prefix is not a match
    assert ask(with_values(data), "Germany Place")["outcome"] == "refuse"
