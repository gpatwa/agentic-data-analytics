"""The 2026-12-11 fixes to the standard-answers eval (owner-approved after the live run): S11 year+month scoring, S16's merchandise key, S16 and S30 wording."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

import duckdb
import pytest
from reference_stack import e2e_standard_eval as s2


def _body(rows):
    return {"outcome": {"outcome": "answer", "result": {"rows": rows}}}


def _case(case_id):
    return next(c for c in s2.QUESTIONS if c.id == case_id)


def test_year_and_month_columns_are_read_as_a_month_only_against_a_month_key():
    case, key = _case("S11"), [("2011-11-01", 100)]
    assert s2.judge(case, key, _body([(2011, 11, 100)]))[0] == "correct"
    assert s2.judge(case, [("2011-11", 100)], _body([(2011, 11, 100)]))[0] == "correct"
    assert s2.judge(case, key, _body([(Decimal(2011), Decimal(11), 100)]))[0] == "correct"
    assert s2.judge(case, key, _body([("2011-11-01", 100)]))[0] == "correct"  # the existing shapes still pass
    assert s2.judge(case, key, _body([(11, 100)]))[0] == "wrong_answer"  # a month without its year
    assert s2.judge(case, key, _body([(2011, 10, 100)]))[0] == "wrong_answer"  # a wrong month
    assert s2.judge(case, key, _body([(2010, 11, 100)]))[0] == "wrong_answer"  # a wrong year
    assert s2.judge(case, key, _body([(2011, 11, 99)]))[0] == "wrong_answer"  # the count still counts
    assert s2.judge(case, key, _body([(2011, 13, 100)]))[0] == "wrong_answer"  # not a month
    assert s2.judge(case, key, _body([(2011.5, 11, 100)]))[0] == "wrong_answer"  # not a whole year
    assert s2.judge(case, key, _body([(1800, 11, 100)]))[0] == "wrong_answer"  # outside 1900 to 2100
    other = s2.StdCase("X", "q", "answer", "ranking")
    assert s2.judge(other, [("Thursday", 5)], _body([(2011, 11, 5)]))[0] == "wrong_answer"  # a non-month key
    assert s2.judge(other, [("11", 5)], _body([(2011, 11, 5)]))[0] == "wrong_answer"


def test_s16_key_leaves_out_the_merchandise_filter_codes(tmp_path):
    con = duckdb.connect()
    con.execute("""CREATE TABLE t (row_id BIGINT, invoice_no VARCHAR, stock_code VARCHAR, description VARCHAR, quantity INTEGER, invoice_ts TIMESTAMP,
        unit_price DECIMAL(12,4), customer_id VARCHAR, country VARCHAR, line_amount DECIMAL(16,4), is_cancellation BOOLEAN, source_sheet VARCHAR)""")
    when = datetime(2011, 1, 5, 10, 0)
    lines = [("B", Decimal("11000")), ("AMAZONFEE", Decimal("5000")), ("POST", Decimal("900")), ("M", Decimal("800")), ("GOOD1", Decimal("12.5"))]
    lines += [(f"G{i:02d}", Decimal(i)) for i in range(1, 13)]  # distinct units and amounts, so no ranking in the other keys is a tie
    lines += [("85123A", Decimal(2)), ("22423", Decimal(3))]  # the codes some other keys are about
    for i, (code, price) in enumerate(lines, 1):
        country = "Germany" if i % 2 else "United Kingdom"
        invoice = str(500000 + (1 if i == 2 else i))  # one invoice with two lines, so no ranking is a tie
        stamp = when if i <= 10 else datetime(2011, 2, 8, 11, 0)
        con.execute("INSERT INTO t VALUES (?, ?, ?, 'x', ?, ?, ?, NULL, ?, ?, false, 'Year 2010-2011')", (i, invoice, code, i, stamp, price, country, price * i))
    con.execute("INSERT INTO t VALUES (99, 'C500099', 'GOOD1', 'x', -1, ?, 12.5, NULL, 'Germany', -12.5, true, 'Year 2010-2011')", (when,))
    con.execute(f"COPY t TO '{(tmp_path / 'online_retail_ii.parquet').as_posix()}' (FORMAT PARQUET)")
    key = s2.keys(tmp_path / "online_retail_ii.parquet")["top_code_avg_price"]
    assert key == [("GOOD1", Decimal("12.5"))]
    assert {"B", "AMAZONFEE", "POST", "M", "ADJUST"} <= s2.NON_MERCHANDISE_CODES and "GOOD1" not in s2.NON_MERCHANDISE_CODES


@pytest.mark.parametrize("case_id", ["S16", "S30"])
def test_s16_and_s30_say_the_goods_were_sold_in_every_phrasing(case_id):
    case = _case(case_id)
    assert len(case.phrasings) == 3
    assert all("sold" in p.lower() for p in case.phrasings)
    assert case.key_name == {"S16": "top_code_avg_price", "S30": "avg_price_85123A"}[case_id]
