"""Hard analytical SQL through the standard path (stages J1 and W2, `docs/design/ANALYTICAL_COVERAGE_DESIGN.md`).

Four of the hard analytical patterns that interview question banks test (the owner set the bar on 2026-12-09). The scenarios, tables and rows
are our own: the question sites' terms forbid reusing their questions, so only the pattern is shared. A consecutive-week streak, a lifecycle
status update, a median from a frequency table and year-on-year growth. Each recorded reply is SQL
the agent wrote, as a model would. It runs through the real standard path (the SQL checker, the column and join checks, an isolated DuckDB
gateway with row limits) and the answer must equal a key computed in plain Python from the same rows. Not a live-model run."""

from __future__ import annotations

import json
import statistics
from datetime import date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import duckdb
import pytest

from app.execution.join_guard import CertifiedJoin
from app.runtime.standard_answers import StandardAnswerService, TenantData, describe_parquet

SESSIONS = [  # (event_id, learner_id, activity, session_date)
    (1, 1, "lesson", date(2022, 4, 17)), (2, 1, "quiz", date(2022, 4, 23)), (3, 1, "lesson", date(2022, 4, 25)),
    (4, 1, "lesson", date(2022, 5, 1)),  # two sessions in the week of 25 April: a week counts once
    (5, 2, "lesson", date(2022, 4, 1)), (6, 2, "quiz", date(2022, 4, 20)), (7, 2, "lesson", date(2022, 5, 2)),  # a quiz but no streak
    (8, 3, "forum_post", date(2022, 4, 4)), (9, 3, "lesson", date(2022, 4, 11)), (10, 3, "lesson", date(2022, 4, 18)),  # a streak, no quiz
    (11, 4, "quiz", date(2022, 6, 6)), (12, 4, "lesson", date(2022, 6, 13)), (13, 4, "lesson", date(2022, 6, 22)),
    (14, 4, "lesson", date(2022, 6, 27)),  # a four-week streak and a quiz
]
LEARNERS = [(1, "otter"), (2, "heron"), (3, "lynx"), (4, "wren")]
STATUS = [("acct-01", "NEW"), ("acct-02", "NEW"), ("acct-03", "ACTIVE"), ("acct-04", "LAPSED"), ("acct-05", "LAPSED")]
RENEWALS = [("acct-02", Decimal("45.00")), ("acct-03", Decimal("100.00")), ("acct-04", Decimal("5.00")), ("acct-06", Decimal("13.00"))]
FREQUENCY = [(1, 2), (2, 2), (3, 3), (4, 1)]  # (items in a basket, number of baskets)
SPEND = [  # (sale_id, store_id, amount, sold_at)
    (1, 101, Decimal("1500.60"), datetime(2019, 12, 31, 12)), (2, 101, Decimal("1000.20"), datetime(2020, 12, 31, 12)),
    (3, 101, Decimal("1246.44"), datetime(2021, 12, 31, 12)), (4, 102, Decimal("800.00"), datetime(2019, 12, 31, 12)),
    (5, 102, Decimal("0.00"), datetime(2020, 12, 31, 12)), (6, 102, Decimal("300.00"), datetime(2021, 12, 31, 12)),
    (7, 103, Decimal("400.00"), datetime(2019, 6, 1)), (8, 103, Decimal("100.00"), datetime(2019, 7, 1)),
    (9, 103, Decimal("600.00"), datetime(2021, 6, 1)),  # no 2020: LAG compares with the previous recorded year (2019)
]

QUESTIONS = {
    "Which learners studied in at least three consecutive weeks and took a quiz? Give their nicknames.": """
WITH weeks AS (SELECT DISTINCT learner_id, date_trunc('week', session_date) AS wk FROM lesson_sessions),
islands AS (SELECT learner_id, wk, wk - INTERVAL 7 DAY * row_number() OVER (PARTITION BY learner_id ORDER BY wk) AS grp FROM weeks),
streaks AS (SELECT learner_id FROM islands GROUP BY learner_id, grp HAVING count(*) >= 3)
SELECT DISTINCT c.nickname FROM learners c
WHERE c.learner_id IN (SELECT learner_id FROM streaks)
  AND EXISTS (SELECT 1 FROM lesson_sessions m WHERE m.learner_id = c.learner_id AND m.activity = 'quiz')
ORDER BY 1""",
    "Which learners studied in the week before and the week after another study week, and took a quiz? (with lag and lead)": """
WITH weeks AS (SELECT DISTINCT learner_id, date_trunc('week', session_date) AS wk FROM lesson_sessions),
n AS (SELECT learner_id, wk, lag(wk) OVER w AS prev_wk, lead(wk) OVER w AS next_wk FROM weeks WINDOW w AS (PARTITION BY learner_id ORDER BY wk))
SELECT DISTINCT c.nickname FROM n JOIN learners c ON n.learner_id = c.learner_id
WHERE n.prev_wk = n.wk - INTERVAL 7 DAY AND n.next_wk = n.wk + INTERVAL 7 DAY
  AND EXISTS (SELECT 1 FROM lesson_sessions m WHERE m.learner_id = n.learner_id AND m.activity = 'quiz')
ORDER BY 1""",
    "What is each account's new plan status after today's renewals?": """
SELECT coalesce(a.account_id, r.account_id) AS account_id,
  CASE WHEN r.amount IS NULL THEN 'LAPSED' WHEN a.status = 'LAPSED' THEN 'WON_BACK' WHEN a.status IS NULL THEN 'NEW' ELSE 'ACTIVE' END AS new_status
FROM plan_status a FULL OUTER JOIN renewals_today r ON a.account_id = r.account_id
ORDER BY 1""",
    "What is the median number of items per basket?": """
WITH c AS (SELECT items, sum(baskets) OVER (ORDER BY items) AS cum, sum(baskets) OVER () AS total FROM basket_size_counts),
lo AS (SELECT min(items) AS s FROM c WHERE cum >= (total + 1) // 2),
hi AS (SELECT min(items) AS s FROM c WHERE cum >= total // 2 + 1)
SELECT round((lo.s + hi.s) / 2.0, 1) AS median FROM lo, hi""",
    "What is each store's year-on-year growth in sales?": """
WITH y AS (SELECT extract(year FROM sold_at) AS year, store_id, sum(amount) AS curr_year_spend FROM store_sales GROUP BY 1, 2),
l AS (SELECT year, store_id, curr_year_spend, lag(curr_year_spend) OVER (PARTITION BY store_id ORDER BY year) AS prev_year_spend FROM y)
SELECT year, store_id, curr_year_spend, prev_year_spend,
  round(100.0 * (curr_year_spend - prev_year_spend) / nullif(prev_year_spend, 0), 2) AS yoy_rate
FROM l ORDER BY store_id, year""",
}
STREAK, STREAK_LAG, STATUS_Q, MEDIAN_Q, YOY_Q = QUESTIONS


def _streak_key(need_both_neighbours: bool) -> list[str]:
    weeks: dict[int, set[date]] = {}
    for _, contact, _, day in SESSIONS:
        weeks.setdefault(contact, set()).add(day - timedelta(days=day.weekday()))  # Monday of the week
    quizzed = {learner for _, learner, kind, _ in SESSIONS if kind == "quiz"}
    names = dict(LEARNERS)
    chosen = []
    for contact, ws in weeks.items():
        ordered = sorted(ws)
        if need_both_neighbours:
            ok = any(w - timedelta(days=7) in ws and w + timedelta(days=7) in ws for w in ordered)
        else:
            run = best = 1
            for a, b in zip(ordered, ordered[1:]):
                run = run + 1 if b - a == timedelta(days=7) else 1
                best = max(best, run)
            ok = best >= 3
        if ok and contact in quizzed:
            chosen.append(names[contact])
    return sorted(chosen)


def _status_key() -> list[tuple[str, str]]:
    before, paid = dict(STATUS), dict(RENEWALS)
    out = []
    for user in sorted(set(before) | set(paid)):
        status = before.get(user)
        if user not in paid:
            new = "LAPSED"
        elif status == "LAPSED":
            new = "WON_BACK"
        elif status is None:
            new = "NEW"
        else:
            new = "ACTIVE"
        out.append((user, new))
    return out


def _median_key() -> float:
    return round(statistics.median([s for s, n in FREQUENCY for _ in range(n)]), 1)


def _yoy_key() -> list[tuple]:
    totals: dict[tuple[int, int], Decimal] = {}
    for _, product, spend, when in SPEND:
        totals[(product, when.year)] = totals.get((product, when.year), Decimal(0)) + spend
    out = []
    for product in sorted({p for p, _ in totals}):
        prev = None
        for year in sorted(y for p, y in totals if p == product):
            curr = totals[(product, year)]
            rate = None if prev in (None, 0) else round(float((curr - prev) / prev * 100), 2)
            out.append((year, product, curr, prev, rate))
            prev = curr
    return out


SPINE_Q = "What were store 103's sales in each month from June to November 2019, including months with none?"
QUESTIONS[SPINE_Q] = """
WITH monthly AS (SELECT date_trunc('month', sold_at) AS m, sum(amount) AS total FROM store_sales WHERE store_id = 103 GROUP BY 1)
SELECT s.m, coalesce(monthly.total, 0) AS total
FROM generate_series(DATE '2019-06-01', DATE '2019-11-01', INTERVAL 1 MONTH) s(m)
LEFT JOIN monthly ON monthly.m = s.m ORDER BY s.m"""


def _spine_key() -> list[tuple]:
    return [(2019, month, sum((a for _, store, a, when in SPEND if store == 103 and (when.year, when.month) == (2019, month)), Decimal("0.00")))
            for month in range(6, 12)]


@pytest.fixture(scope="module")
def service(tmp_path_factory):
    folder = tmp_path_factory.mktemp("patterns")
    con = duckdb.connect()
    tables = {
        "lesson_sessions": ("session_id INTEGER, learner_id INTEGER, activity VARCHAR, session_date DATE", SESSIONS),
        "learners": ("learner_id INTEGER, nickname VARCHAR", LEARNERS),
        "plan_status": ("account_id VARCHAR, status VARCHAR", STATUS),
        "renewals_today": ("account_id VARCHAR, amount DECIMAL(10,2)", RENEWALS),
        "basket_size_counts": ("items INTEGER, baskets INTEGER", FREQUENCY),
        "store_sales": ("sale_id INTEGER, store_id INTEGER, amount DECIMAL(12,2), sold_at TIMESTAMP", SPEND),
    }
    sources = {}
    for name, (columns, rows) in tables.items():
        con.execute(f"CREATE TABLE {name} ({columns})")
        con.executemany(f"INSERT INTO {name} VALUES ({', '.join('?' * len(rows[0]))})", rows)
        sources[name] = folder / f"{name}.parquet"
        con.execute(f"COPY {name} TO '{sources[name].as_posix()}' (FORMAT PARQUET)")
    from app.execution.duckdb_gateway import DuckDBGateway

    joins = (CertifiedJoin("lesson_sessions", ("learner_id",), "learners", ("learner_id",), "many_to_one"),
             CertifiedJoin("plan_status", ("account_id",), "renewals_today", ("account_id",), "one_to_one"))
    data = TenantData(gateway=DuckDBGateway(sources, allowed_root=folder, isolated=True), tables=describe_parquet(sources), joins=joins)

    class Recorded:
        def complete_json(self, *, prompt, schema, max_tokens):
            question = json.loads(prompt.rsplit("Request: ", 1)[1])
            return {"sql": QUESTIONS[question].strip(), "reading": "recorded"}

    svc = StandardAnswerService(lambda _rid: Recorded(), lambda _tenant: data)
    return lambda question: svc._make(SimpleNamespace(request_text=question, request_id="tester:1"), data)


def _rows(record):
    assert record.status == "answered", (record.status, record.reason)
    return [tuple(r) for r in record.result.rows]


def test_consecutive_week_streak_gaps_and_islands(service):
    assert [r[0] for r in _rows(service(STREAK))] == _streak_key(need_both_neighbours=False) == ["otter", "wren"]


def test_consecutive_week_streak_with_lag_and_lead(service):
    assert [r[0] for r in _rows(service(STREAK_LAG))] == _streak_key(need_both_neighbours=True)


def test_lifecycle_status_full_outer_join(service):
    assert _rows(service(STATUS_Q)) == _status_key()


def test_median_from_a_frequency_table(service):
    ((median,),) = _rows(service(MEDIAN_Q))
    assert float(median) == _median_key() == 2.5


def test_year_on_year_growth_with_lag(service):
    got = [(int(y), p, Decimal(c), None if pr is None else Decimal(pr), None if r is None else float(r)) for y, p, c, pr, r in _rows(service(YOY_Q))]
    assert got == _yoy_key()
    assert (2020, 102, Decimal("0.00"), Decimal("800.00"), -100.0) in got and (2021, 102, Decimal("300.00"), Decimal("0.00"), None) in got  # no division by zero


def test_a_date_spine_shows_the_months_with_no_sales(service):
    got = [(m.year, m.month, Decimal(t)) for m, t in _rows(service(SPINE_Q))]
    assert got == _spine_key()
    assert (2019, 8, Decimal("0.00")) in got and len(got) == 6  # a month with no sale is shown as zero, not left out


def test_the_expanding_median_is_still_refused_row_generators_are_not_allowed(service):
    import re

    expand = "SELECT round(median(items), 1) AS median FROM basket_size_counts, generate_series(1, baskets) AS g(i)"
    svc_question = next(q for q in QUESTIONS if q == MEDIAN_Q)
    QUESTIONS[svc_question], kept = expand, QUESTIONS[svc_question]
    try:
        record = service(MEDIAN_Q)
    finally:
        QUESTIONS[svc_question] = kept
    assert record.status == "rejected" and re.search("generate_series|table-valued|cross join", record.reason)


STAFF = [(1, None, "ava"), (2, 1, "ben"), (3, 1, "cat"), (4, 2, "dev"), (5, 4, "eli")]  # (id, manager id, name)


def test_a_recursive_org_chart_needs_a_depth_bound(tmp_path):
    from app.execution.duckdb_gateway import DuckDBGateway

    path = tmp_path / "staff.parquet"
    con = duckdb.connect()
    con.execute("CREATE TABLE staff (staff_id INTEGER, manager_id INTEGER, name VARCHAR)")
    con.executemany("INSERT INTO staff VALUES (?, ?, ?)", STAFF)
    con.execute(f"COPY staff TO '{path.as_posix()}' (FORMAT PARQUET)")
    data = TenantData(gateway=DuckDBGateway({"staff": path}, allowed_root=tmp_path, isolated=True), tables=describe_parquet({"staff": path}))
    chart = """WITH RECURSIVE chart AS (SELECT staff_id, name, 0 AS depth FROM staff WHERE manager_id IS NULL
UNION ALL SELECT s.staff_id, s.name, c.depth + 1 FROM staff s JOIN chart c ON s.manager_id = c.staff_id {bound})
SELECT name, depth FROM chart ORDER BY depth, name"""

    def ask(sql):
        class Recorded:
            def complete_json(self, *, prompt, schema, max_tokens):
                return {"sql": sql, "reading": "recorded"}

        return StandardAnswerService(lambda _rid: Recorded(), lambda _tenant: data)._make(SimpleNamespace(request_text="Org chart?", request_id="t:1"), data)

    def depth(staff_id):
        manager = next(m for i, m, _ in STAFF if i == staff_id)
        return 0 if manager is None else depth(manager) + 1

    assert _rows(ask(chart.format(bound="WHERE c.depth < 10"))) == sorted(((name, depth(i)) for i, _, name in STAFF), key=lambda r: (r[1], r[0]))
    refused = ask(chart.format(bound=""))
    assert refused.status == "rejected" and "depth bound" in refused.reason
