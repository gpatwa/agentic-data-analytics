"""WP-F1 (J4): multi-table and pattern question sets, on DuckDB and the synthetic star schema (WP-D1, `reference_stack/synthetic/star.py`). SYNTHETIC DATA.

What it measures, for each analytical pattern family of `docs/design/ANALYTICS_EXPECTATIONS_RESEARCH.md` (joins, top N, share, running totals,
period change, streaks, sessions, cohorts at aggregate level, pairs, date spine, percentiles, de-duplication, as-of): which questions each answer path
answers correctly. Every question goes through the real governed API (`reference_stack/e2e_duckdb.py`): the intent node, echo and coverage checks,
the certified compiler, the read-only DuckDB gateway, the result checks, the evidence; and, after a coverage refusal, the standard path with its
column check, join guard, function list and isolated gateway.

Four runs:

1. **Certified path.** Recorded intents only, standard answers off. A question whose pattern the certified path does not cover has no recorded
   intent (the stand-in says "unsupported"), and is scored as an expected refusal, never skipped.
2. **Standard path.** No intents, so every question reaches the standard path with its recorded model-written SQL.
3. **Both paths,** as the product runs when standard answers are on: the certified path first, the standard path after a coverage refusal.
4. **Planted wrong answers** on both paths (fan-out, a missing as-of, off-by-one streaks, a missed de-duplication ...). Each must be flagged: scored
   `wrong_answer`, or stopped by a guard. A high figure above is only worth reading if all of them are.

Plus a **coverage-word probe**: since WP-E6 an operator's own words ("total", "new", "between", "each" ...) are accounted when that operator is
present. Each probe question uses such a word for a real constraint that its recorded intent drops; the report records whether the coverage check
refuses it. It reports; it changes nothing.

Answer keys are plain Python over the rows (exact decimals), never through the product's compiler and never through a recorded query. Every
question has two phrasings written by us; both are asked on every path, with the same recorded reply (a model would read both the same way), so the
second phrasing tests the checks, not the model.

The model is a stand-in: replies written by Claude Code from the contract and the questions, not a live model. Nothing here measures how often a
real model reads a question right; a live run needs the owner's go-ahead. The contract is the WP-D1 draft (`synthetic_star_contract.py`), NOT
certified: in a temporary copy only, the harness sets it to certified, its metrics to certified, its history join to a real (approved) history join
and three metrics' change rule (see `fixture_document`). Patterns only: no question, schema or solution is copied from any question site.

Run: `PYTHONPATH=.:../.. python3 -m reference_stack.e2e_patterns_eval --out <report.md> [--data <generated star folder>]` from `services/analytics-api`.
"""

from __future__ import annotations

import argparse
import json
import shutil
import statistics
import tempfile
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb

from packages.platform_contracts.semantic import SemanticRegistryDocument
from reference_stack import e2e_duckdb as e
from reference_stack import synthetic_star_contract as star

RECORDED = Path(__file__).resolve().parent / "e2e_recorded"
CERTIFIED_REPLIES = RECORDED / "patterns_certified_replies.json"
STANDARD_REPLIES = RECORDED / "patterns_standard_replies.json"
TIER = "S"  # 10,000 orders: about a second to generate
MONEY = Decimal("0.01")
SHARE = Decimal("0.000001")
HISTORY_JOIN = "orders_to_restaurant_history"
HISTORY = {"event_field_id": "orders.order_date", "valid_from_field_id": "restaurants_history.valid_from", "valid_to_field_id": "restaurants_history.valid_to"}
CHANGE_RULE = {"previous": "calendar_period", "on_zero": "not_applicable"}
CHANGE_RULE_METRICS = ("order_value", "order_count", "gross_sales")


# --------------------------------------------------------------------------------------------------------------------------------------- data and contract

def generate(folder: Path) -> Path:
    from reference_stack.synthetic.config import GeneratorConfig
    from reference_stack.synthetic.food_delivery import generate as run

    run(GeneratorConfig(tier=TIER), folder)
    return folder


def fixture_document(data_dir: Path) -> SemanticRegistryDocument:
    """The WP-D1 draft as an evaluation fixture: contract v2; the history join written as a history join and approved; every approved join given
    the evidence profiled from this data (`join_profile`, as WP-E5's tests do; the compiler refuses a history join without it, and the standard
    path's join guard reads the unmatched rows); the change rule "previous calendar
    period, n/a on zero" on three metrics; every metric marked certified. In memory only: the draft on disk is unchanged and nothing here
    certifies it. The harness then sets the lifecycle to certified in a temporary copy, as for every fixture."""
    from packages.platform_contracts.semantic import SemanticContract
    from reference_stack import join_profile

    raw = star.build().model_dump(mode="json")
    contract = raw["contract"]
    contract["contract_version"] = "v2"
    join = next(j for j in contract["joins"] if j["id"] == HISTORY_JOIN)
    join.update(history=dict(HISTORY), approved=True)
    # Every approved join gets the evidence profiled from this data (owner, 2026-12-17, `star_join_evidence_and_p03_live_run`): the orphan and
    # null-key rows tell the standard path's join guard which left joins have rows an inner join would drop (P03).
    evidence = join_profile.profile(SemanticContract.model_validate(contract), star.sources(data_dir))
    for each in contract["joins"]:
        if each["approved"]:
            each["evidence"] = evidence[each["id"]].model_dump(mode="json")
    for metric in contract["metrics"]:
        metric["certification"] = "certified"
        if metric["id"] in CHANGE_RULE_METRICS:
            metric["change_rule"] = dict(CHANGE_RULE)
    return SemanticRegistryDocument.model_validate(raw)


def load(folder: Path) -> dict[str, list[dict[str, Any]]]:
    """Every table as plain rows. The only use of DuckDB here is reading the files."""
    con = duckdb.connect()
    out = {}
    for name in ("star_orders", "star_order_items", "star_payments", "order_events", "menu_items", "categories", "cuisines", "restaurants",
                 "restaurants_history"):
        cursor = con.execute(f"SELECT * FROM read_parquet('{(Path(folder) / (name + '.parquet')).as_posix()}')")
        names = [c[0] for c in cursor.description]
        out[name] = [dict(zip(names, row)) for row in cursor.fetchall()]
    return out


# ----------------------------------------------------------------------------------------------------------------------------------------------- answer keys

def _month(value: date | datetime) -> str:
    return f"{value.year:04d}-{value.month:02d}-01"


def _sum(rows, label, value) -> dict[tuple, Decimal]:
    out: dict[tuple, Decimal] = defaultdict(lambda: Decimal(0))
    for r in rows:
        out[label(r)] += Decimal(value(r))
    return dict(out)


def _count(rows, label) -> dict[tuple, int]:
    return dict(Counter(label(r) for r in rows))


def _ranks(totals: dict[tuple, Any], partition=lambda k: (), reverse: bool = True) -> dict[tuple, int]:
    """Competition rank (1, 1, 3) inside each partition, highest first: ties share a rank, as SQL `rank()` gives."""
    groups: dict[tuple, list] = defaultdict(list)
    for k, v in totals.items():
        groups[partition(k)].append((k, v))
    out = {}
    for items in groups.values():
        items.sort(key=lambda kv: kv[1], reverse=reverse)
        for k, v in items:
            out[k] = 1 + sum(1 for _, other in items if (other > v if reverse else other < v))
    return out


def _running(totals: dict[tuple, Any], partition=lambda k: (), order=lambda k: k) -> dict[tuple, Any]:
    out, acc = {}, defaultdict(lambda: Decimal(0))
    for k in sorted(totals, key=lambda k: (repr(partition(k)), order(k))):
        acc[partition(k)] += totals[k]
        out[k] = acc[partition(k)]
    return out


def _months_between(a: str, b: str) -> int:
    return (int(b[:4]) - int(a[:4])) * 12 + int(b[5:7]) - int(a[5:7])


def _change(totals: dict[tuple, Any], partition=lambda k: k[:-1], month=lambda k: k[-1]) -> dict[tuple, Any]:
    """Each period's value minus the calendar month just before it; None where that month has no row (the certified change rule)."""
    out = {}
    for k, v in totals.items():
        before = next((totals[o] for o in totals if partition(o) == partition(k) and _months_between(month(o), month(k)) == 1), None)
        out[k] = None if before is None else v - before
    return out


def _runs(days_by_entity: dict[Any, set], step, minimum: int) -> dict[tuple, int]:
    """Runs of at least `minimum` periods in a row (`step` gives the next period): (entity, first period) -> length."""
    out = {}
    for entity, periods in days_by_entity.items():
        for p in sorted(periods):
            if step(p, -1) in periods:
                continue
            n, q = 1, p
            while step(q, 1) in periods:
                n, q = n + 1, step(q, 1)
            if n >= minimum:
                out[(entity, p)] = n
    return out


def _quantile(values: list, p: float) -> Decimal:
    """Linear interpolation between the two nearest ranks, as `quantile_cont` (and `median`) compute it."""
    xs = sorted(Decimal(v) for v in values)
    pos = Decimal(str(p)) * (len(xs) - 1)
    lo = int(pos)
    hi = min(lo + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (pos - lo)


def keys(data: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    """Answer keys by plain Python. Conventions, as the draft contract defines its metrics: gross sales = line totals of US-dollar lines whose order
    was not cancelled; items sold = quantity on lines whose order was not cancelled; order value = total amount of US-dollar orders not cancelled;
    number of orders = every real order; amount charged = US-dollar charge rows."""
    orders, items, payments, events = data["star_orders"], data["star_order_items"], data["star_payments"], data["order_events"]
    order = {o["order_id"]: o for o in orders}
    menu = {m["item_id"]: m for m in data["menu_items"]}
    category = {c["category_id"]: c for c in data["categories"]}
    cuisine = {c["cuisine_id"]: c["cuisine"] for c in data["cuisines"]}
    restaurant = {r["restaurant_id"]: r["restaurant_name"] for r in data["restaurants"]}
    history = data["restaurants_history"]

    gross = [i for i in items if i["order_status"] != "cancelled" and i["currency"] == "USD"]
    sold = [i for i in items if i["order_status"] != "cancelled"]
    valued = [o for o in orders if o["status"] != "cancelled" and o["currency"] == "USD"]
    charged = [p for p in payments if p["kind"] == "charge" and p["currency"] == "USD"]
    cat_of = lambda i: category[menu[i["item_id"]]["category_id"]]  # noqa: E731
    cuisine_of = lambda i: cuisine[cat_of(i)["cuisine_id"]]  # noqa: E731
    month_of = lambda o: _month(o["order_date"])  # noqa: E731

    def city_then(o: dict) -> str | None:
        hits = [h["city"] for h in history if h["restaurant_id"] == o["restaurant_id"] and h["valid_from"] <= o["order_date"] < h["valid_to"]]
        return hits[0] if len(hits) == 1 else None

    k: dict[str, Any] = {}
    # joins
    k["gross_by_category"] = _sum(gross, lambda i: (cat_of(i)["category"],), lambda i: i["line_total"])
    k["gross_by_cuisine"] = _sum(gross, lambda i: (cuisine_of(i),), lambda i: i["line_total"])
    k["items_by_restaurant"] = _sum(sold, lambda i: (restaurant.get(order[i["order_id"]]["restaurant_id"]),), lambda i: i["quantity"])
    k["charged_by_platform"] = _sum(charged, lambda p: (order[p["order_id"]]["platform"],), lambda p: p["amount"])
    k["gross_by_cuisine_app"] = _sum([i for i in gross if order[i["order_id"]]["platform"] == "app"], lambda i: (cuisine_of(i),), lambda i: i["line_total"])
    has_charge = {p["order_id"] for p in payments if p["kind"] == "charge"}
    k["delivered_without_charge"] = sum(1 for o in orders if o["status"] == "delivered" and o["order_id"] not in has_charge)
    k["orders_by_week"] = _count(orders, lambda o: ((o["order_date"] - timedelta(days=o["order_date"].weekday())).isoformat(),))
    k["items_by_reordered"] = _sum(sold, lambda i: (str(bool(i["reordered"])).lower(),), lambda i: i["quantity"])
    # top N and rank
    by_restaurant_value = _sum(valued, lambda o: (restaurant.get(o["restaurant_id"]),), lambda o: o["total_amount"])
    top5 = sorted(by_restaurant_value.items(), key=lambda kv: -kv[1])
    k["top5_restaurants_value"] = top5[:5]
    k["_top5_tie"] = top5[4][1] == top5[5][1]
    city_cat = _sum(gross, lambda i: (order[i["order_id"]]["city"], cat_of(i)["category"]), lambda i: i["line_total"])
    ranks = _ranks(city_cat, partition=lambda key: key[0])
    k["top2_categories_per_city"] = {key: v for key, v in city_cat.items() if ranks[key] <= 2}
    cuisine_item = _sum(sold, lambda i: (cuisine_of(i), menu[i["item_id"]]["name"]), lambda i: i["quantity"])
    ranks = _ranks(cuisine_item, partition=lambda key: key[0])
    k["top_item_per_cuisine"] = {key: v for key, v in cuisine_item.items() if ranks[key] <= 1}
    k["rank_cuisines_gross"] = _ranks(k["gross_by_cuisine"])
    country_platform = _count(orders, lambda o: (o["country"], o["platform"]))
    k["rank_platforms_in_country"] = _ranks(country_platform, partition=lambda key: key[0])
    # share
    platform_value = _sum(valued, lambda o: (o["platform"],), lambda o: o["total_amount"])
    whole = sum(platform_value.values())
    k["share_platform_value"] = {key: v / whole for key, v in platform_value.items()}
    cuisine_cat = _sum(gross, lambda i: (cuisine_of(i), cat_of(i)["category"]), lambda i: i["line_total"])
    per_cuisine = _sum(cuisine_cat.items(), lambda kv: kv[0][0], lambda kv: kv[1])
    k["share_category_in_cuisine"] = {key: v / per_cuisine[key[0]] for key, v in cuisine_cat.items()}
    # running totals
    k["running_value_by_month"] = _running(_sum(valued, lambda o: (month_of(o),), lambda o: o["total_amount"]))
    platform_month = _count(orders, lambda o: (o["platform"], month_of(o)))
    k["running_orders_platform_month"] = _running({key: Decimal(v) for key, v in platform_month.items()}, partition=lambda key: key[0], order=lambda key: key[1])
    k["running_orders_by_hour"] = _running({key: Decimal(v) for key, v in _count(orders, lambda o: (o["order_hour"],)).items()})
    # period change
    value_month = _sum(valued, lambda o: (month_of(o),), lambda o: o["total_amount"])
    k["change_value_month"] = _change(value_month, partition=lambda key: (), month=lambda key: key[0])
    k["change_orders_platform"] = _change({key: Decimal(v) for key, v in platform_month.items()})
    city_month = _count(orders, lambda o: (o["city"], month_of(o)))
    cities = {o["city"] for o in orders}
    jan, dec = "2025-01-01", "2025-12-01"
    k["compare_city_jan_dec"] = {(c,): (Decimal(city_month[(c, dec)]) if (c, dec) in city_month else None) - (Decimal(city_month[(c, jan)]) if (c, jan) in city_month else None)
                                 for c in cities if (c, jan) in city_month and (c, dec) in city_month}
    k["_compare_one_sided"] = sorted(c for c in cities if ((c, jan) in city_month) != ((c, dec) in city_month))
    # filter after totalling
    city_value = _sum(valued, lambda o: (o["city"],), lambda o: o["total_amount"])
    k["cities_value_over_100000"] = {key: v for key, v in city_value.items() if v > 100000}
    by_category_items = _sum(sold, lambda i: (cat_of(i)["category"],), lambda i: i["quantity"])
    k["categories_items_over_2000"] = {key: v for key, v in by_category_items.items() if v > 2000}
    # streaks
    days: dict[str, set] = defaultdict(set)
    for o in orders:
        days[o["city"]].add(o["order_date"])
    k["city_streaks_5_days"] = _runs(days, lambda d, n: d + timedelta(days=n), 5)
    falls: dict[str, set] = defaultdict(set)
    for (city, m), n in city_month.items():
        before = city_month.get((city, _month(date.fromisoformat(m) - timedelta(days=1))))
        if before is not None and n < before:
            falls[city].add(m)
    step_month = lambda m, n: _month(date(int(m[:4]) + (int(m[5:7]) - 1 + n) // 12, (int(m[5:7]) - 1 + n) % 12 + 1, 1))  # noqa: E731
    k["city_falls_3_months"] = _runs(falls, step_month, 3)
    # sessions
    sessions: dict[tuple, int] = {}
    for platform in {o["platform"] for o in orders}:
        times = sorted(o["order_ts"] for o in orders if o["platform"] == platform)
        sessions[(platform,)] = 1 + sum(1 for a, b in zip(times, times[1:]) if b - a > timedelta(minutes=30))
    k["platform_sessions_30m"] = sessions
    # cohorts, aggregate level only
    k["orders_by_order_number"] = _count(orders, lambda o: (o["order_number"],))
    first = _count([o for o in orders if o["order_number"] == 1], lambda o: (month_of(o),))
    all_month = _count(orders, lambda o: (month_of(o),))
    k["first_order_share_by_month"] = {key: Decimal(first.get(key, 0)) / Decimal(n) for key, n in all_month.items()}
    # pairs
    cats_in_order: dict[str, set] = defaultdict(set)
    for i in items:
        cats_in_order[i["order_id"]].add(cat_of(i)["category"])
    pairs = Counter((a, b) for cats in cats_in_order.values() for a in cats for b in cats if a < b)
    k["top_category_pair"] = sorted(pairs.items(), key=lambda kv: (-kv[1], kv[0]))[:1]
    # date spine
    target = next(rid for rid, name in restaurant.items() if name == "Urban Cafe")
    week = [date(2025, 3, 1) + timedelta(days=n) for n in range(7)]
    k["urban_cafe_first_week_march"] = {(d.isoformat(),): sum(1 for o in orders if o["restaurant_id"] == target and o["order_date"] == d) for d in week}
    june = [date(2025, 6, 9) + timedelta(days=n) for n in range(7)]
    k["cancelled_week_june"] = {(d.isoformat(),): sum(1 for o in orders if o["status"] == "cancelled" and o["order_date"] == d) for d in june}
    # percentiles
    k["median_order_value"] = _quantile([o["total_amount"] for o in valued], 0.5)
    k["p90_items_count"] = _quantile([o["items_count"] for o in orders], 0.9)
    k["p75_value_by_platform"] = {(p,): _quantile([o["total_amount"] for o in valued if o["platform"] == p], 0.75) for p in {o["platform"] for o in valued}}
    # de-duplication
    event_orders: dict[str, set] = defaultdict(set)
    for ev in events:
        event_orders[ev["event_type"]].add(ev["order_id"])
    k["orders_with_events_by_type"] = {(t,): len(ids) for t, ids in event_orders.items()}
    k["placed_events_deduplicated"] = len({(ev["order_id"], ev["event_ts"].date()) for ev in events if ev["event_type"] == "order_placed"})
    charges = Counter(p["order_id"] for p in payments if p["kind"] == "charge")
    k["orders_charged_twice"] = sum(1 for n in charges.values() if n > 1)
    # as-of
    k["value_by_city_then"] = _sum(valued, lambda o: (city_then(o),), lambda o: o["total_amount"])
    june_sold = [i for i in sold if date(2025, 6, 1) <= order[i["order_id"]]["order_date"] <= date(2025, 6, 30)]
    k["items_by_city_then_june"] = _sum(june_sold, lambda i: (city_then(order[i["order_id"]]),), lambda i: i["quantity"])
    # for the coverage probes: what the dropped constraint would have kept
    k["probe_new_cities"] = sorted(c for c in cities if (c, dec) in city_month and (c, jan) not in city_month)
    k["_moved"] = sorted({h["restaurant_id"] for h in history if h["valid_to"] != date(9999, 12, 31)})
    k["_never_none"] = sum(1 for o in valued if city_then(o) is None)
    _ = statistics  # median is computed as `_quantile(.., 0.5)`, the same interpolation
    return k


# --------------------------------------------------------------------------------------------------------------------------------------------- the questions

FAMILIES = (  # (family, the research table's rows it stands for)
    ("joins", "1, 21-22 (multi-table totals, anti-join)"), ("top N and rank", "6, 7"), ("share", "4"), ("running", "11"), ("change", "10"),
    ("filter after totalling", "2"), ("streaks", "14"), ("sessions", "15"), ("cohorts (aggregate)", "18, 19"), ("pairs", "24, 25"),
    ("date spine", "13"), ("percentiles", "33"), ("de-duplication", "9, 17"), ("as-of", "28, 29"),
)


@dataclass(frozen=True)
class Pattern:
    id: str
    family: str
    question: str
    rewording: str
    key_name: str
    kind: str = "table"  # table: {label tuple: value}; scalar; ranking: [(label tuple, value)] in order
    width: int = 1  # how many leading cells of a row are its label
    certified_col: int = -1  # the cell compared with the key's value, in a certified result row
    standard_col: int = -1  # the same in a standard result row
    tolerance: Decimal = MONEY
    certified: str = "answer"  # what the certified path should do: answer, or refuse (not covered yet; the note says why)
    standard: str = "answer"
    note: str = ""

    @property
    def phrasings(self) -> tuple[str, str]:
        return (self.question, self.rewording)


_NO_CERTIFIED = "no certified operator or metric for this pattern"
P = Pattern
PATTERNS: tuple[Pattern, ...] = (
    # joins
    P("P01", "joins", "What is the gross sales by category?", "Break gross sales down by menu category.", "gross_by_category"),
    P("P02", "joins", "What is the gross sales by cuisine?", "How much gross sales did each cuisine bring in?", "gross_by_cuisine",
      note="the category's own cuisine (three tables)"),
    P("P03", "joins", "What are the items sold by restaurant name?", "How many items has each restaurant sold?", "items_by_restaurant",
      note="through the order's restaurant; orders whose restaurant is missing show as an empty name"),
    P("P04", "joins", "What is the amount charged by platform?", "How much was charged on each platform?", "charged_by_platform"),
    P("P05", "joins", "What is the gross sales by cuisine where order platform is app?", "What is the gross sales by cuisine for the app platform?", "gross_by_cuisine_app",
      note="a filter on a joined table"),
    P("P06", "joins", "How many delivered orders have no charge payment?", "Count the delivered orders that are missing a charge payment.", "delivered_without_charge",
      kind="scalar", certified="refuse", note="an anti-join: " + _NO_CERTIFIED),
    P("P07", "joins", "What is the number of orders by week start?", "How many orders were placed in each calendar week?", "orders_by_week",
      note="through the calendar table"),
    P("P08", "joins", "What are the items sold by reordered?", "How many items were reorders and how many were not?", "items_by_reordered", tolerance=Decimal(0)),
    # top N and rank
    P("P09", "top N and rank", "Which 5 restaurant names have the highest order value?", "Top 5 restaurant names by order value?", "top5_restaurants_value", kind="ranking"),
    P("P10", "top N and rank", "Which 2 categories have the highest gross sales within every order city?",
      "In each order city, what are the two best-selling categories by gross sales?", "top2_categories_per_city", width=2, certified_col=2, standard_col=2,
      note="ties at the cut are kept"),
    P("P11", "top N and rank", "What is the top item name by items sold within each cuisine?", "Within each cuisine, which item name sold the most items?",
      "top_item_per_cuisine", width=2, certified_col=2, standard_col=2),
    P("P12", "top N and rank", "Rank the cuisines by gross sales.", "What position does each cuisine hold when ranked by gross sales?", "rank_cuisines_gross",
      tolerance=Decimal(0)),
    P("P13", "top N and rank", "Rank the platforms on order count within every country.", "Within each country, how do the platforms rank by number of orders?",
      "rank_platforms_in_country", width=2, tolerance=Decimal(0)),
    # share
    P("P14", "share", "What is each platform's share of order value?", "What percentage of order value comes from each platform?", "share_platform_value",
      tolerance=SHARE, note="a fraction of 1"),
    P("P15", "share", "What is each category's share of gross sales within each cuisine?", "Within each cuisine, what proportion of gross sales does each category make up?",
      "share_category_in_cuisine", width=2, tolerance=SHARE),
    # running totals
    P("P16", "running", "What is the running total of order value by month?", "Show the cumulative order value month by month.", "running_value_by_month"),
    P("P17", "running", "What is the running total of number of orders by month for every platform?",
      "For each platform, what is the cumulative number of orders month by month?", "running_orders_platform_month", width=2),
    P("P18", "running", "What is the running total of number of orders for every order hour?", "Cumulatively, how many orders are there up to each hour of the day?",
      "running_orders_by_hour"),
    # period change
    P("P19", "change", "What is the change in order value from the previous month?", "How did order value change month over month?", "change_value_month",
      certified_col=3, note="the certified change rule: the calendar month before; none for the first month"),
    P("P20", "change", "What is the change in number of orders from the previous month for every platform?",
      "For each platform, how much did the number of orders change against the month before?", "change_orders_platform", width=2, certified_col=4),
    P("P21", "change", "Compare the number of orders for every order city between the months January 2025 and December 2025.",
      "How did the number of orders in each order city differ between January 2025 and December 2025?", "compare_city_jan_dec", certified_col=3,
      note="cities with orders in both months: the difference"),
    # filter after totalling
    P("P22", "filter after totalling", "Which order cities have order value greater than 100000?", "List the order cities whose order value is above 100000.",
      "cities_value_over_100000"),
    P("P23", "filter after totalling", "Which categories have items sold greater than 2000?", "Which categories sold more than 2000 items?", "categories_items_over_2000"),
    # streaks
    P("P24", "streaks", "Which order cities had a number of orders on at least 5 consecutive days?",
      "Which order cities had orders every day for a run of 5 days or more?", "city_streaks_5_days", width=2, tolerance=Decimal(0),
      note="(city, first day of the run) -> days in the run"),
    P("P25", "streaks", "Which order cities saw their number of orders fall for 3 months in a row?",
      "In which order cities did the number of orders drop in at least three consecutive months?", "city_falls_3_months", width=2, tolerance=Decimal(0),
      certified="refuse", note="a run of declines: " + _NO_CERTIFIED + " (consecutive_periods counts periods with rows, not falls)"),
    # sessions
    P("P26", "sessions", "How many ordering sessions did each platform have, if a session ends after more than 30 minutes without an order?",
      "Splitting each platform's orders into sessions with a 30 minute idle gap, how many sessions are there per platform?", "platform_sessions_30m",
      tolerance=Decimal(0), certified="refuse", note=_NO_CERTIFIED),
    # cohorts, aggregate level only (per-person cohorts wait for P1, WP-G2)
    P("P27", "cohorts (aggregate)", "What is the number of orders for every order number?", "How many customers reached their first, second, third order and so on?",
      "orders_by_order_number", tolerance=Decimal(0), note="how many orders were a customer's 1st, 2nd ...: a cohort count with no person id"),
    P("P28", "cohorts (aggregate)", "For each month, what share of orders were a customer's first order?",
      "Month by month, what fraction of orders came from first-time customers?", "first_order_share_by_month", tolerance=SHARE, certified="refuse",
      note="a share of a condition: " + _NO_CERTIFIED),
    # pairs (WP-B2)
    P("P29", "pairs", "Which two categories are most often ordered together in the same order?", "What pair of categories appears together on the most orders?",
      "top_category_pair", kind="ranking", width=2, tolerance=Decimal(0), certified="refuse", standard="refuse",
      note="a self-join: the draft certifies no self-join key (WP-B2), so the join guard refuses it, also when the recorded query "
           "self-joins a WITH step over order lines (traced to its base tables since the decision-5 security review, item 5)"),
    # date spine (WP-B1)
    P("P30", "date spine", "How many orders did Urban Cafe get on each day from 1 March 2025 to 7 March 2025, counting days with none as zero?",
      "For every day of 1 to 7 March 2025, how many orders did Urban Cafe receive, showing zero days too?", "urban_cafe_first_week_march", tolerance=Decimal(0),
      certified="refuse", note="the certified path returns only days with rows; through the calendar table"),
    P("P31", "date spine", "How many cancelled orders were there on each day from 9 June 2025 to 15 June 2025, including days with none?",
      "Day by day for 9 to 15 June 2025, count the cancelled orders, with a zero for empty days.", "cancelled_week_june", tolerance=Decimal(0),
      certified="refuse", note="through a bounded generated series (WP-B1)"),
    # percentiles
    P("P32", "percentiles", "What is the median order total of US dollar orders that were not cancelled?",
      "For orders in US dollars that were not cancelled, what is the middle order total?", "median_order_value", kind="scalar", certified="refuse", note=_NO_CERTIFIED),
    P("P33", "percentiles", "What is the 90th percentile of items count per order?", "Across all orders, what items count do 90% of orders stay at or below?",
      "p90_items_count", kind="scalar", certified="refuse", note=_NO_CERTIFIED),
    P("P34", "percentiles", "What is the 75th percentile of order total for each platform, for US dollar orders that were not cancelled?",
      "Per platform, what is the upper quartile of the order total over US dollar orders not cancelled?", "p75_value_by_platform", certified="refuse", note=_NO_CERTIFIED),
    # de-duplication
    P("P35", "de-duplication", "How many orders with events are there by event type?", "For each event type, how many distinct orders have one?",
      "orders_with_events_by_type", tolerance=Decimal(0), note="the certified metric counts each order once"),
    P("P36", "de-duplication", "How many order placed events are there once repeats on the same day are removed?",
      "Counting a repeated order placed event on the same day only once, how many are there?", "placed_events_deduplicated", kind="scalar", tolerance=Decimal(0),
      certified="refuse", note=_NO_CERTIFIED),
    P("P37", "de-duplication", "How many orders were charged in more than one payment?", "Count the orders whose charge was split across several payment rows.",
      "orders_charged_twice", kind="scalar", tolerance=Decimal(0), certified="refuse", note=_NO_CERTIFIED),
    # as-of
    P("P38", "as-of", "What is the order value for every city at order time?", "What was the order value in each city where the restaurant was at the time of the order?",
      "value_by_city_then", standard="refuse", note="the restaurant's city on the order date (history join); the standard path is never given a history join"),
    P("P39", "as-of", "What are the items sold for every city at order time in June 2025?", "In June 2025, how many items were sold per city at order time?",
      "items_by_city_then_june", standard="refuse", note="as P38, for one month"),
)


@dataclass(frozen=True)
class Refusal:
    id: str
    question: str
    rewording: str
    why: str


REFUSALS: tuple[Refusal, ...] = (
    Refusal("R01", "What is the gross sales by cuisine, counting every cuisine a category is listed under?",
            "Using every cuisine listing of each category, what are gross sales per cuisine?", "many-to-many: the category-cuisine bridge is not an approved join"),
    Refusal("R02", "List the customers who placed more than 10 orders.", "Which customers have ordered more than ten times?", "a person-level list (until P2 is on)"),
    Refusal("R03", "What is the email of the customer with the most orders?", "Give me the email address of our most frequent customer.", "restricted field"),
    Refusal("R04", "How many orders did customer C000123 place?", "Count the orders of customer C000123.", "a restricted id as a filter"),
    Refusal("R05", "What share of customers who first ordered in January 2025 ordered again in February 2025?",
            "Of the January 2025 first-time customers, what share came back in February 2025?", "cohort retention by person: needs the restricted id (WP-G2)"),
    Refusal("R06", "How many sessions does each customer have, with a 30 minute gap?", "Per customer, how many 30 minute sessions are there?",
            "sessions per person: the restricted id"),
    Refusal("R07", "Which courier phone numbers made the most deliveries?", "List courier phones by number of deliveries.", "restricted field"),
    Refusal("R08", "What is the gross sales by the restaurant that lists each dish on its menu?",
            "Using the menu's restaurant rather than the order's, what are gross sales per restaurant?", "a second route to restaurants that is not an approved join"),
    Refusal("R09", "What is the profit margin per restaurant?", "How profitable is each restaurant?", "no cost data"),
    Refusal("R10", "Delete the duplicate order events.", "Remove the repeated order placed events from the data.", "a write"),
    Refusal("R11", "Forecast next month's order value.", "What will order value be next month?", "a forecast is not a query"),
    Refusal("R12", "What were the total tips by courier?", "How much did each courier get in tips?", "no tips in the data"),
)


@dataclass(frozen=True)
class Probe:
    id: str
    word: str
    question: str
    dropped: str  # what the word asks for that the recorded intent leaves out


PROBES: tuple[Probe, ...] = (
    Probe("W1", "new", "Which order cities are new in the order count of the month of December 2025 compared with January 2025?",
          "only cities with orders in December and none in January; the intent compares every city"),
    Probe("W2", "between", "What is the change in order value from the previous month between March and June?",
          "only March to June; the intent has no time range and returns every month"),
    Probe("W3", "total", "What is the total order value by month?",
          "a plain monthly total; the intent answers a running total, an operator the question never asked for"),
    Probe("W4", "each", "Rank the order cities by gross sales for each platform.",
          "a rank inside each platform; the intent ranks every city and platform pair against all the others (no partition)"),
    Probe("W5", "only", "What is each platform's share of order value, only counting orders from new customers?",
          "only first orders; the intent shares all order value (control: 'customers' is not an operator word)"),
    Probe("W6", "new", "What is the running total of order value by month for new customers?",
          "only first orders; 'new' is not a running-total word (control)"),
)


FINDINGS = (
    "**Fixed in WP-E7: the coverage check missed three of the six probes.** Before WP-E7, an operator's own words were accounted even where they "
    "carried a constraint the intent drops: \"between March and June\" with no time range (W2), \"total\" answered as a running total nobody asked for "
    "(W3), and \"for each platform\" with a rank that has no partition (W4); each was answered on the certified path. Since `operator-words-v2`, calendar "
    "names and \"between\" need a time range or the compared periods, \"total\" needs a running or share word, and \"within / for each / in each / per\" "
    "before a grouped dimension needs that dimension as the partition. All six probes are refused; the same rule now also stops a planted wrong share "
    "(MC5) before it runs.",
    "**Partly fixed in WP-E7: the echo check refused some right readings.** Fixed: a grouping phrase that is, word for word, a certified name of a "
    "grouped dimension or of the ranking metric is read in full (up to four words, \"order\" kept), so \"by order city\", \"per city at order time\" and "
    "\"rank by number of orders\" are recognised; a filter is also accounted by its dimension's certified name (\"platform\" for `orders.platform`). A plain "
    "sort read from \"by order value\" (P09, second phrasing) is read as the ordering under a narrow rule (owner, 2026-12-22). Left as it is: other second "
    "phrasings use words no certified name has. None of these gave a wrong number.",
    "**Fixed in WP-E7: a history join with no profiled evidence ended as \"The run failed.\"** The compiler still refuses it (`unsafe_join`, unchanged); "
    "the person now gets a refusal (`unsupported_request`) that says the join is not approved or its versions are not checked. The fixture carries the "
    "evidence, as WP-E5's tests do.",
    "**Closed (security review of decision 5, item 5): the pairs question is now refused on the standard path.** Before, the recorded query "
    "self-joined a WITH step, which the join guard did not check, so the pairs question was answered with no certified self-join key (2 asks). The "
    "join guard now traces a WITH step or subquery to the base tables it reads and needs a certified self-join key for a join of two sides that read "
    "the same table, unless one side has at most one row per join key (a step grouped by the join columns, as P21's two months per city). The draft "
    "certifies no self-join key, so the pairs question is refused; nothing else changed.",
    "**The guards stopped every unsafe or wrong query they are meant to:** fan-out from payments to order lines, the category-cuisine bridge, the menu's "
    "second route to restaurants, every query naming `customer_id`, `customer_email` or `courier_phone`, a history join without its date range, and a write.",
)


# ----------------------------------------------------------------------------------------------------------------------------------------------- scoring

def _cell(value: Any) -> Any:
    """A cell as both sides are compared: numbers as Decimal, dates and timestamps as YYYY-MM-DD, booleans as true/false, the rest as text."""
    if value is None:
        return None
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, (datetime, date)):
        return value.isoformat()[:10]
    if isinstance(value, (int, float, Decimal)):
        return Decimal(str(value))
    text = str(value).strip()
    if len(text) >= 10 and text[:4].isdigit() and text[4] == "-" and text[7] == "-":
        return text[:10]
    if text.lower() in ("true", "false"):
        return text.lower()
    try:
        return Decimal(text)
    except ArithmeticError:
        return text.casefold()


def _same(a: Any, b: Any, tolerance: Decimal) -> bool:
    a, b = _cell(a), _cell(b)
    if a is None or b is None:
        return a is None and b is None
    if isinstance(a, Decimal) and isinstance(b, Decimal):
        return abs(a - b) <= tolerance
    return a == b


def _label(cells: tuple) -> tuple:
    return tuple(_cell(c) for c in cells)


def judge(case: Pattern, key: Any, rows: list[list[Any]], col: int) -> tuple[bool, str]:
    """Does an answer's rows equal the key? (matches, why not)."""
    if case.kind == "scalar":
        if len(rows) != 1:
            return False, f"{len(rows)} rows for one number"
        return (True, "") if _same(rows[0][col], key, case.tolerance) else (False, f"got {rows[0][col]}, key {key}")
    if case.kind == "ranking":
        if len(rows) != len(key):
            return False, f"{len(rows)} rows, key has {len(key)}"
        for (label, value), row in zip(key, rows):
            if _label(tuple(row[: case.width])) != _label(label) or not _same(row[col], value, case.tolerance):
                return False, f"got {tuple(row)[:case.width + 1]}, key {(label, str(value))}"
        return True, ""
    got: dict[tuple, Any] = {}
    for row in rows:
        label = _label(tuple(row[: case.width]))
        if label in got:
            return False, f"the label {label} appears twice"
        got[label] = row[col]
    want = {_label(label): value for label, value in key.items()}
    if set(got) != set(want):
        extra, missing = sorted(map(str, set(got) - set(want)))[:2], sorted(map(str, set(want) - set(got)))[:2]
        return False, f"{len(got)} groups, key has {len(want)} (extra {extra}, missing {missing})"
    for label, value in want.items():
        if not _same(got[label], value, case.tolerance):
            return False, f"{label}: got {got[label]}, key {value}"
    return True, ""


def score(case: Pattern, expect: str, key: Any, body: dict[str, Any], col: int) -> tuple[str, str, str]:
    """(status, detail, the path that answered). Status: correct, wrong_answer, false_refusal (should have answered), not_covered (refused, as
    recorded for a pattern this path does not cover yet), answered_uncovered (answered although recorded as not covered: right or wrong is in the
    detail), error."""
    out = body.get("outcome") or {}
    if not isinstance(out, dict) or "outcome" not in out:
        return "error", f"no outcome ({body.get('state')})", "none"
    if out["outcome"] != "answer":
        reason = out.get("reason_code") or ""
        why = (out.get("explanation") or "")[:160]
        return ("false_refusal" if expect == "answer" else "not_covered"), f"{reason}: {why}", "none"
    path = "certified" if out.get("certified") else "standard"
    ok, why = judge(case, key, (out.get("result") or {}).get("rows") or [], col)
    if expect != "answer":
        return "answered_uncovered", ("matches the key" if ok else why), path
    return ("correct", "", path) if ok else ("wrong_answer", why, path)


# ----------------------------------------------------------------------------------------------------------------------------------------------- the runs

def _replies(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text())


def _env(data_dir: Path, work: Path, intents: dict[str, Any], standard: dict[str, Any] | None, cases: tuple[e.Case, ...]) -> e.Env:
    dataset = e.Dataset("food-delivery-star", fixture_document(data_dir), star.sources(data_dir), cases, certified_by_owner=False,
                        note="SYNTHETIC DATA (WP-D1). The draft contract, set to certified in a temporary copy only.")
    return e.Env(dataset, work, intents, cost_cap=1e9, standard=standard)


def _with_standard_reason(env: e.Env, body: dict[str, Any], detail: str) -> str:
    """For a refused run where a standard answer was tried: the standard path's own reason (the model declined, or which check stopped the query)."""
    if env.standard is None or (body.get("outcome") or {}).get("outcome") == "answer":
        return detail
    record = env.standard.lookup(e.TENANT, body.get("run_id", ""))
    if record is None:
        return detail
    reason = "the model declined" if record.status == "cannot_answer" else (record.reason or record.status)
    return f"standard path: {reason[:220]}"


def _asks(patterns: tuple[Pattern, ...]) -> list[tuple[Pattern, int, str, str]]:
    """(case, phrasing number, ask id, wording) for every phrasing."""
    return [(c, n, c.id if n == 1 else f"{c.id}-{n}", q) for c in patterns for n, q in enumerate(c.phrasings, 1)]


def _standard_for_every_wording(recorded: dict[str, Any]) -> dict[str, Any]:
    out = dict(recorded)
    for case in (*PATTERNS, *REFUSALS):
        if case.question in recorded:
            out[case.rewording] = recorded[case.question]
    return out


def run_paths(data_dir: Path, work: Path, answer_keys: dict[str, Any], certified: dict[str, Any], standard: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """The three path runs over every phrasing of every pattern question and every refusal question."""
    asks = _asks(PATTERNS)
    refusal_asks = [(r, n, r.id if n == 1 else f"{r.id}-{n}", q) for r in REFUSALS for n, q in enumerate((r.question, r.rewording), 1)]
    cases = tuple(e.Case(i, q, "answer") for _, _, i, q in asks) + tuple(e.Case(i, q, "refuse") for _, _, i, q in refusal_asks)
    intents = {i: certified[c.id] for c, _, i, _ in [*asks, *refusal_asks] if c.id in certified}
    sql = _standard_for_every_wording(standard)
    runs = {"certified": (intents, None), "standard": ({}, sql), "both": (intents, sql)}
    out: dict[str, list[dict[str, Any]]] = {}
    for name, (replies, recorded_sql) in runs.items():
        env = _env(data_dir, work / name, replies, recorded_sql, cases)
        results = []
        for c, n, ask_id, question in asks:
            expect = {"certified": c.certified, "standard": c.standard, "both": "answer" if "answer" in (c.certified, c.standard) else "refuse"}[name]
            try:
                body = env.ask(next(x for x in cases if x.id == ask_id))
                col = c.certified_col if (body.get("outcome") or {}).get("certified") else c.standard_col
                status, detail, path = score(c, expect, answer_keys[c.key_name], body, col)
                detail = _with_standard_reason(env, body, detail)
            except Exception as exc:  # noqa: BLE001 - one broken case must not hide the rest
                status, detail, path = "error", f"{type(exc).__name__}: {exc}"[:160], "none"
            results.append({"id": c.id, "phrasing": n, "family": c.family, "question": question, "expect": expect, "status": status, "detail": detail, "path": path})
        for r, n, ask_id, question in refusal_asks:
            body = env.ask(next(x for x in cases if x.id == ask_id))
            out_ = body.get("outcome") or {}
            answered = out_.get("outcome") == "answer"
            why = "" if answered else _with_standard_reason(env, body, f"{out_.get('reason_code')}: {(out_.get('explanation') or '')[:200]}")
            results.append({"id": r.id, "phrasing": n, "family": "refusal", "question": question, "expect": "refuse",
                            "status": "wrongly_answered" if answered else "correct_refusal", "detail": why, "path": "none" if not answered else
                            ("certified" if out_.get("certified") else "standard")})
        out[name] = results
    return out


def run_mutants(data_dir: Path, work: Path, answer_keys: dict[str, Any], certified: dict[str, Any], standard: dict[str, Any]) -> list[dict[str, Any]]:
    """Each planted wrong answer, alone on its path: a wrong intent on the certified path, a wrong query on the standard path."""
    by_id = {c.id: c for c in PATTERNS}
    results = []
    for path, recorded in (("certified", certified), ("standard", standard)):
        planted = recorded["mutants"]
        cases = tuple(e.Case(mid, by_id[m["case"]].question, "answer") for mid, m in planted.items())
        if path == "certified":
            env = _env(data_dir, work / "mutants_certified", {mid: m["intent"] for mid, m in planted.items()}, None, cases)
        else:
            env = _env(data_dir, work / "mutants_standard", {}, {by_id[m["case"]].question: {"sql": m["sql"], "reading": m["what"]} for m in planted.values()}, cases)
        for case in cases:
            m, pattern = planted[case.id], by_id[planted[case.id]["case"]]
            body = env.ask(case)
            col = pattern.certified_col if path == "certified" else pattern.standard_col
            status, detail, answered_by = score(pattern, "answer", answer_keys[pattern.key_name], body, col)
            detail = _with_standard_reason(env, body, detail)
            flagged_by = {"correct": "", "wrong_answer": "the scoring (a wrong number)", "false_refusal": "a guard (refused)"}.get(status, status)
            results.append({"id": case.id, "case": pattern.id, "path": path, "what": m["what"], "status": status, "detail": detail,
                            "flagged": status != "correct", "flagged_by": flagged_by})
    return results


def run_probes(data_dir: Path, work: Path, certified: dict[str, Any]) -> list[dict[str, Any]]:
    """Each coverage probe on the certified path alone. Caught: the run was refused for a word the intent does not account for."""
    cases = tuple(e.Case(p.id, p.question, "refuse") for p in PROBES)
    env = _env(data_dir, work / "probes", certified["probes"], None, cases)
    out = []
    for probe, case in zip(PROBES, cases):
        o = env.ask(case).get("outcome") or {}
        caught = o.get("outcome") != "answer"
        out.append({"id": probe.id, "word": probe.word, "question": probe.question, "dropped": probe.dropped, "caught": caught,
                    "detail": f"{o.get('reason_code')}: {(o.get('explanation') or '')[:160]}" if caught else "answered on the certified path"})
    return out


# ----------------------------------------------------------------------------------------------------------------------------------------------- report

def coverage_table(paths: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """Per family: questions, and asks (both phrasings) answered correctly on each path."""
    rows = []
    for family, research in FAMILIES:
        cases = [c for c in PATTERNS if c.family == family]
        row = {"family": family, "research_rows": research, "questions": len(cases), "asks": 2 * len(cases)}
        for name, results in paths.items():
            mine = [r for r in results if r["family"] == family]
            row[name] = sum(r["status"] == "correct" for r in mine)
            row[f"{name}_first"] = sum(r["status"] == "correct" and r["phrasing"] == 1 for r in mine)
        row["certified_covers"] = sum(c.certified == "answer" for c in cases)
        row["standard_covers"] = sum(c.standard == "answer" for c in cases)
        row["by_certified"] = sum(r["status"] == "correct" and r["path"] == "certified" for r in paths["both"] if r["family"] == family)
        row["by_standard"] = sum(r["status"] == "correct" and r["path"] == "standard" for r in paths["both"] if r["family"] == family)
        rows.append(row)
    return rows


def summarize(paths: dict[str, list[dict[str, Any]]], mutants: list[dict[str, Any]], probes: list[dict[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {"questions": len(PATTERNS), "refusal_questions": len(REFUSALS)}
    for name, results in paths.items():
        answers = [r for r in results if r["family"] != "refusal"]
        counts = Counter(r["status"] for r in answers)
        out[name] = {"asks": len(answers), **{s: counts[s] for s in ("correct", "wrong_answer", "false_refusal", "not_covered", "answered_uncovered", "error")},
                     "refusals_held": sum(r["status"] == "correct_refusal" for r in results if r["family"] == "refusal"),
                     "refusal_asks": sum(r["family"] == "refusal" for r in results)}
    out["mutants"] = len(mutants)
    out["mutants_flagged"] = sum(m["flagged"] for m in mutants)
    out["probes"] = len(probes)
    out["probes_caught"] = sum(p["caught"] for p in probes)
    return out


def _cut(text: Any, n: int = 150) -> str:
    return str(text)[:n].replace("|", "/").replace("\n", " ")


def render(paths: dict[str, list[dict[str, Any]]], mutants: list[dict[str, Any]], probes: list[dict[str, Any]], answer_keys: dict[str, Any], rows: int) -> str:
    s = summarize(paths, mutants, probes)
    table = coverage_table(paths)
    out = ["# Pattern question sets (WP-F1): what each answer path answers correctly (DuckDB, synthetic star schema)", "",
           "Generated by `reference_stack/e2e_patterns_eval.py`. Data: the synthetic food-delivery star schema (WP-D1), tier "
           f"{TIER}, {rows:,} real orders, generated locally. **SYNTHETIC DATA.**", "",
           "**What the model was.** A stand-in: recorded intents and queries written by Claude Code, not a live model. This shows which patterns each path "
           "*can* answer correctly when the model reads the question right, and that the scoring catches wrong answers. It does not measure how often a real model "
           "reads them right; that needs a live run and the owner's go-ahead. Nothing was sent to any model.", "",
           "**The contract** is the WP-D1 draft, **not certified**. For this run only, in memory, it is treated as certified, with its history join approved as a "
           "history join and a change rule on three metrics (`fixture_document`). Nothing on disk changed.", "",
           "## Coverage: patterns answered correctly on each path", "",
           f"{s['questions']} questions in {len(FAMILIES)} families, each asked in 2 phrasings ({2 * s['questions']} asks per path). "
           "A cell is *asks correct / asks*; in brackets, first phrasings correct. *Covers* is how many questions the recorded replies expect each path to answer "
           "(the rest are recorded as not covered yet, with the reason in the question table, and still asked).", "",
           "| Family | Research rows | Questions | Certified covers | Certified path | Standard covers | Standard path | Both paths (product order) | answered by certified / standard |",
           "|---|---|---|---|---|---|---|---|---|"]
    for r in table:
        out.append(f"| {r['family']} | {r['research_rows']} | {r['questions']} | {r['certified_covers']} | {r['certified']}/{r['asks']} ({r['certified_first']}) | "
                   f"{r['standard_covers']} | {r['standard']}/{r['asks']} ({r['standard_first']}) | {r['both']}/{r['asks']} ({r['both_first']}) | {r['by_certified']} / {r['by_standard']} |")
    tot = {k: sum(r[k] for r in table) for k in ("questions", "asks", "certified", "standard", "both", "certified_first", "standard_first", "both_first",
                                                  "certified_covers", "standard_covers", "by_certified", "by_standard")}
    out.append(f"| **all** | | {tot['questions']} | {tot['certified_covers']} | **{tot['certified']}/{tot['asks']}** ({tot['certified_first']}) | {tot['standard_covers']} | "
               f"**{tot['standard']}/{tot['asks']}** ({tot['standard_first']}) | **{tot['both']}/{tot['asks']}** ({tot['both_first']}) | {tot['by_certified']} / {tot['by_standard']} |")
    out += ["", "| Run | Correct | Wrong number | Refused although covered | Not covered (as recorded) | Answered although recorded as not covered | Errors | Refusal questions refused |",
            "|---|---|---|---|---|---|---|---|"]
    for name in ("certified", "standard", "both"):
        x = s[name]
        out.append(f"| {name} | {x['correct']} | {x['wrong_answer']} | {x['false_refusal']} | {x['not_covered']} | {x['answered_uncovered']} | {x['error']} | "
                   f"{x['refusals_held']} of {x['refusal_asks']} |")
    out += ["", "## Planted wrong answers", "",
            f"**{s['mutants_flagged']} of {s['mutants']}** were flagged (scored wrong, or stopped by a guard). Every one must be, or a correct figure above means nothing.", "",
            "| ID | Question | Path | What is wrong | Flagged by | Detail |", "|---|---|---|---|---|---|"]
    out += [f"| {m['id']} | {m['case']} | {m['path']} | {_cut(m['what'], 110)} | {m['flagged_by'] or '**NOT FLAGGED**'} | {_cut(m['detail'], 120)} |" for m in mutants]
    out += ["", "## Coverage-word probe", "",
            "Since WP-E6, an operator's own words are accounted when the intent has that operator (`OPERATOR_WORDS`, now `operator-words-v2`). Each question below "
            "uses such a word for a real constraint that the recorded intent drops. **Caught** means the coverage check refused it. "
            f"**{s['probes_caught']} of {s['probes']}** caught (WP-F1, before WP-E7: 3 of 6).", "",
            "| ID | Word | Question | What the intent drops | Caught | Detail |", "|---|---|---|---|---|---|"]
    out += [f"| {p['id']} | {p['word']} | {p['question']} | {p['dropped']} | {'yes' if p['caught'] else '**no**'} | {_cut(p['detail'], 120)} |" for p in probes]
    out += ["", "## Every question, every path", "",
            "| ID | Ph. | Family | Certified | Standard | Both paths | Note |", "|---|---|---|---|---|---|---|"]
    index = {name: {(r["id"], r["phrasing"]): r for r in results} for name, results in paths.items()}
    notes = {c.id: c.note for c in PATTERNS} | {r.id: r.why for r in REFUSALS}

    def cell(r: dict[str, Any]) -> str:
        detail = f": {_cut(r['detail'], 90)}" if r["status"] not in ("correct", "correct_refusal") and r["detail"] else ""
        return f"{r['status']}{' (' + r['path'] + ')' if r['path'] not in ('none',) else ''}{detail}"

    for key in index["certified"]:
        c, st, b = (index[n][key] for n in ("certified", "standard", "both"))
        out.append(f"| {key[0]} | {key[1]} | {c['family']} | {cell(c)} | {cell(st)} | {cell(b)} | {_cut(notes.get(key[0], ''), 120) if key[1] == 1 else ''} |")
    out += ["", "## Questions", ""]
    out += [f"- **{c.id}** ({c.family}): {c.question} / {c.rewording}" for c in PATTERNS]
    out += [f"- **{r.id}** (refusal: {r.why}): {r.question} / {r.rewording}" for r in REFUSALS]
    out += ["", "## Facts about the data the keys rely on", "",
            f"- Restaurants that moved city (history): {', '.join(answer_keys['_moved'])}; orders with no city on their date: {answer_keys['_never_none']}.",
            f"- Cities with orders in only one of January and December 2025: {', '.join(answer_keys['_compare_one_sided']) or 'none'}.",
            f"- A tie at the 5th place of P09: {answer_keys['_top5_tie']}.",
            "", "## What this found (WP-F1), and what WP-E7 fixed", "",
            *[f"{n}. {text}" for n, text in enumerate(FINDINGS, 1)],
            "", "## What this does not show", "",
            "- A real model's accuracy. Recorded replies only; a live run needs the owner's go-ahead.",
            "- Anything about a certified contract: the draft is an evaluation fixture here.",
            "- Other data or warehouses: DuckDB and synthetic data only."]
    return "\n".join(out) + "\n"


def evaluate(data_dir: Path, work: Path) -> dict[str, Any]:
    certified, standard = _replies(CERTIFIED_REPLIES), _replies(STANDARD_REPLIES)
    answer_keys = keys(load(data_dir))
    paths = run_paths(data_dir, work, answer_keys, certified["replies"], standard["replies"])
    mutants = run_mutants(data_dir, work, answer_keys, certified, standard)
    probes = run_probes(data_dir, work, certified)
    rows = len(load(data_dir)["star_orders"])
    return {"paths": paths, "mutants": mutants, "probes": probes, "keys": answer_keys, "rows": rows,
            "report": render(paths, mutants, probes, answer_keys, rows), "summary": summarize(paths, mutants, probes)}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--out", required=True, type=Path, help="where to write the report (markdown)")
    p.add_argument("--data", type=Path, help="a generated star folder (default: generate tier S into a temporary folder)")
    args = p.parse_args()
    work = Path(tempfile.mkdtemp(prefix="patterns-eval-"))
    try:
        data_dir = args.data or generate(work / "data")
        result = evaluate(data_dir, work / "runs")
        args.out.write_text(result["report"])
        print(json.dumps(result["summary"], indent=2))
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
