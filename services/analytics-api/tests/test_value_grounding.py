"""WP-A2 (G3): a model query that compares a column with a value the column does not hold is refused with the closest real values."""

from __future__ import annotations

from types import SimpleNamespace

import duckdb
import pytest

from app.execution.duckdb_gateway import DuckDBGateway
from app.execution.gateway import QueryRejected
from app.runtime.standard_answers import StandardAnswerService, TenantData, describe_parquet
from app.runtime.value_grounding import certified_known_values, check_values

COUNTRIES = ("France", "Germany", "United Arab Emirates", "United Kingdom", "Unspecified")
KNOWN = {"country": COUNTRIES, "status": ("Completed", "Pending")}


def refused(sql: str, known=KNOWN) -> str:
    with pytest.raises(QueryRejected) as caught:
        check_values(sql, known)
    return str(caught.value)


@pytest.mark.parametrize("sql", [
    "SELECT count(*) AS n FROM t WHERE country = 'United Kingdom'",
    "SELECT count(*) AS n FROM t WHERE 'France' = country",
    "SELECT count(*) AS n FROM t WHERE country <> 'Germany'",
    "SELECT count(*) AS n FROM t WHERE t.country IN ('France', 'Germany')",
    "SELECT count(*) AS n FROM t WHERE \"Country\" NOT IN ('France')",
    "SELECT count(*) AS n FROM t WHERE country = status",
    "SELECT count(*) AS n FROM t WHERE country IN (SELECT country FROM t)",
])
def test_exact_values_pass(sql):
    check_values(sql, KNOWN)


def test_a_wrong_case_is_refused_and_the_real_spelling_is_suggested():
    message = refused("SELECT count(*) AS n FROM t WHERE country = 'united kingdom'")
    assert "country" in message and "'united kingdom'" in message and "'United Kingdom'" in message


@pytest.mark.parametrize("sql", [
    "SELECT count(*) AS n FROM t WHERE status IN ('Completed', 'Finished')",
    "SELECT count(*) AS n FROM t WHERE status NOT IN ('Finished')",
    "SELECT count(*) AS n FROM t WHERE NOT status = 'Finished'",
    "SELECT count(*) AS n FROM t WHERE status != 'Finished'",
    "SELECT sum(CASE WHEN t.STATUS = 'Finished' THEN 1 ELSE 0 END) AS n FROM t",
    "WITH a AS (SELECT status FROM t WHERE status = 'Finished') SELECT count(*) AS n FROM a",
])
def test_one_bad_value_anywhere_is_refused(sql):
    assert "'Finished'" in refused(sql)


def test_an_abbreviation_that_is_not_in_the_data_is_refused_with_the_full_name_suggested():
    """'UK' was S2's planted wrong literal (S19) before values were checked; the real certified list is used here."""
    from reference_stack import online_retail_contract as orc

    message = refused("SELECT COUNT(*) AS lines FROM online_retail_ii WHERE country = 'UK' AND unit_price > 10", certified_known_values([orc.build_sold()]))
    assert "country has no value 'UK'" in message and "'United Kingdom'" in message


def test_at_most_five_values_are_suggested():
    known = {"code": tuple(f"AB{i}" for i in range(20))}
    message = refused("SELECT 1 AS x FROM t WHERE code = 'AB'", known)
    assert 1 <= message.count("'AB") - 1 <= 5  # minus the bad value itself


@pytest.mark.parametrize("sql", [
    "SELECT count(*) AS n FROM t WHERE city = 'Atlantis'",  # no list for this column
    "SELECT count(*) AS n FROM t WHERE country LIKE 'united%'",
    "SELECT count(*) AS n FROM t WHERE country ILIKE 'united kingdom'",
    "SELECT count(*) AS n FROM t WHERE lower(country) = 'united kingdom'",
    "SELECT count(*) AS n FROM t WHERE country > 'M'",
    "SELECT count(*) AS n FROM (SELECT CASE WHEN country = 'France' THEN 'FR' ELSE 'other' END AS country FROM t) s WHERE country = 'FR'",  # a new column of the same name
])
def test_what_is_not_checked(sql):
    check_values(sql, KNOWN)


def _contract(fields):
    return SimpleNamespace(lifecycle="certified", contract=SimpleNamespace(fields=[SimpleNamespace(**f) for f in fields]))


def _field(name, values=(), classification="internal"):
    return {"physical_name": name, "known_values": list(values), "classification": classification}


def test_known_values_come_from_the_contract_and_never_from_a_restricted_or_confidential_column():
    document = _contract([_field("Country", ["France"]), _field("segment", ["Gold-Secret"], "confidential"), _field("customer_id", [], "restricted"),
                          _field("note")])
    assert certified_known_values([document]) == {"country": ("France",)}


def test_a_name_that_is_restricted_or_unlisted_in_any_table_is_not_checked():
    listed = _contract([_field("region", ["North"]), _field("tier", ["A"])])
    other = _contract([_field("region", ["Secret"], "confidential"), _field("tier")])
    assert certified_known_values([listed, other]) == {}
    assert certified_known_values([listed, _contract([_field("tier", ["B"])])])["tier"] == ("A", "B")


def test_a_draft_contract_gives_no_values():
    with pytest.raises(ValueError):
        certified_known_values([SimpleNamespace(lifecycle="draft", contract=SimpleNamespace(fields=[]))])


def test_a_restricted_columns_values_never_appear_in_a_message():
    known = certified_known_values([_contract([_field("country", COUNTRIES), _field("segment", ["Gold-Secret"], "confidential")])])
    check_values("SELECT 1 AS x FROM t WHERE segment = 'Gold-Secre'", known)  # not checked, so nothing to suggest
    assert "Gold-Secret" not in refused("SELECT 1 AS x FROM t WHERE country = 'Gold-Secre'", known)


def test_through_the_service_a_wrong_value_is_corrected_on_retry(tmp_path):
    con = duckdb.connect()
    con.execute("CREATE TABLE orders (country VARCHAR)")
    con.executemany("INSERT INTO orders VALUES (?)", [("United Kingdom",), ("United Kingdom",), ("France",)])
    path = tmp_path / "orders.parquet"
    con.execute(f"COPY orders TO '{path.as_posix()}' (FORMAT PARQUET)")
    data = TenantData(gateway=DuckDBGateway({"orders": path}, allowed_root=tmp_path, isolated=True), tables=describe_parquet({"orders": path}), known_values=KNOWN)
    prompts = []

    class Model:
        def complete_json(self, *, prompt, schema, max_tokens):
            prompts.append(prompt)
            value = "United Kingdom" if "'United Kingdom'" in prompt else "united kingdom"  # corrects only from the suggestion
            return {"sql": f"SELECT count(*) AS n FROM orders WHERE country = '{value}'", "reading": "x"}

    service = StandardAnswerService(lambda _rid: Model(), lambda _t: data)
    record = service._make(SimpleNamespace(request_text="How many UK orders?", request_id="tester:1"), data)
    assert record.status == "answered" and record.result.rows[0][0] == 2
    assert [a["outcome"] for a in record.attempts] == ["rejected", "answered"] and len(prompts) == 2


def test_the_reference_stack_gives_the_standard_path_the_certified_values():
    from reference_stack import online_retail_contract as orc

    known = certified_known_values([orc.build_sold()])
    assert "United Kingdom" in known["country"] and "customer_id" not in known
