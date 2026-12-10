"""Data and helpers shared by the analysis-operator and history-join tests.

Two data sets: a small retail table in the Online Retail II shape, hand-written so that ties, a zero total, a missing month and repeated events are
all there on purpose; and the synthetic star schema (`reference_stack/synthetic/star.py`, SYNTHETIC DATA). Answer keys are worked out in the tests
from plain Python rows, never through the compiler.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import duckdb
from reference_stack import e2e_online_retail as retail
from reference_stack import synthetic_star_contract as star

from app.compiler import DuckDBCompilerAdapter
from app.execution.duckdb_gateway import DuckDBGateway
from app.execution.gateway import ExecutionLimits
from packages.platform_contracts.analytics_intent import AnalyticalIntent
from packages.platform_contracts.semantic import SemanticContract

# (invoice_no, country, product, quantity, amount, day, is_cancellation)
RETAIL = [
    ("A1", "United Kingdom", "Widget", 10, 60, datetime(2011, 1, 3), False),
    ("A1", "United Kingdom", "Widget", 4, 40, datetime(2011, 1, 3), False),  # the same product twice on one invoice
    ("A2", "United Kingdom", "Gadget", 5, 100, datetime(2011, 1, 9), False),  # Widget and Gadget tie at 100
    ("A3", "United Kingdom", "Doodad", 5, 50, datetime(2011, 2, 1), False),
    ("A4", "United Kingdom", "Thing", 1, 10, datetime(2011, 2, 15), False),
    ("A5", "United Kingdom", "Thing", 3, 30, datetime(2011, 4, 5), False),  # nothing anywhere in March
    ("B1", "France", "Widget", 4, 40, datetime(2011, 1, 4), False),
    ("B2", "France", "Gadget", 2, 20, datetime(2011, 2, 7), False),
    ("B3", "France", "Gadget", 6, 60, datetime(2011, 4, 8), False),
    ("C1", "Germany", "Widget", 1, 0, datetime(2011, 1, 5), False),  # a country whose sales total zero
    ("C2", "Germany", "Gadget", 1, 0, datetime(2011, 2, 5), False),
    ("C3", "Germany", "Gadget", 2, 25, datetime(2011, 4, 5), False),
    ("D1", "Spain", "Widget", -2, -20, datetime(2011, 1, 6), True),  # cancellations only: no sales at all
]


def sales_rows() -> list[dict]:
    keys = ("invoice", "country", "product", "quantity", "amount", "day", "cancelled")
    return [row for row in (dict(zip(keys, r)) for r in RETAIL) if not row["cancelled"]]


def totals(rows, key, value="amount") -> dict:
    out = defaultdict(int)
    for row in rows:
        out[key(row)] += row[value] if value else 1
    return dict(out)


def month(value) -> str:
    return value.strftime("%Y-%m")


def plain(value):
    """A cell as the keys write it: whole decimals as ints, timestamps as YYYY-MM-DD."""
    if isinstance(value, Decimal) and value == value.to_integral_value():
        return int(value)
    if hasattr(value, "strftime"):
        return value.strftime("%Y-%m-%d")
    return value


def write_retail(directory: Path) -> dict[str, Path]:
    path = directory / f"{retail.TABLE}.parquet"
    con = duckdb.connect()
    con.execute("CREATE TABLE t (row_id INTEGER, invoice_no VARCHAR, stock_code VARCHAR, description VARCHAR, quantity INTEGER, invoice_ts TIMESTAMP, "
                "unit_price DECIMAL(12,4), customer_id VARCHAR, country VARCHAR, line_amount DECIMAL(16,4), is_cancellation BOOLEAN, source_sheet VARCHAR)")
    con.executemany("INSERT INTO t VALUES (?, ?, 'S', ?, ?, ?, 1, 'c1', ?, ?, ?, 's')",
                    [(n, inv, product, qty, day, country, amount, cancelled) for n, (inv, country, product, qty, amount, day, cancelled) in enumerate(RETAIL)])
    con.execute(f"COPY t TO '{path.as_posix()}' (FORMAT PARQUET)")
    con.close()
    return {retail.TABLE: path}


def retail_contract(mutate=None) -> SemanticContract:
    raw = retail.contract(3)["contract"]
    if mutate:
        mutate(raw)
    return SemanticContract.model_validate(raw)


def star_contract(mutate=None) -> SemanticContract:
    """The synthetic draft as a v2 contract, so its approved many-to-one joins are used. Still a draft."""
    raw = star.build().contract.model_dump(mode="json")
    raw["contract_version"] = "v2"
    if mutate:
        mutate(raw)
    return SemanticContract.model_validate(raw)


def ask(contract: SemanticContract, metrics, by=(), dataset=None, **extra) -> AnalyticalIntent:
    metrics = [metrics] if isinstance(metrics, str) else metrics
    home = next((m.dataset_id for m in contract.metrics if m.id == metrics[0]), contract.datasets[0].id)
    temporal = {d.id for d in contract.dimensions if d.dimension_type == "temporal"}
    groups = [g if isinstance(g, dict) else {"dimension_id": g, **({"time_granularity": "month"} if g in temporal else {})} for g in by]
    return AnalyticalIntent.model_validate({
        "query_id": "q", "tenant_id": contract.tenant_id, "dataset_id": dataset or home,
        "semantic_contract": {"contract_id": contract.id, "contract_version": contract.version},
        "metrics": [{"metric_id": m} for m in metrics], "group_by": groups, "limit": 1000, **extra,
    })


def run(data: tuple[Path, dict], contract: SemanticContract, intent: AnalyticalIntent, compiler=None):
    """Compile and run through the DuckDB gateway, SQL validator included. Returns the plan, the column names and the rows."""
    plan = (compiler or DuckDBCompilerAdapter()).compile(intent, contract)
    result = DuckDBGateway(data[1], allowed_root=data[0]).execute(plan, limits=ExecutionLimits(max_rows=10_000))
    assert not result.truncated
    return plan, result.columns, [tuple(plain(v) for v in row) for row in result.rows]


def parquet_rows(directory: Path, name: str) -> list[dict]:
    cursor = duckdb.connect().execute(f"SELECT * FROM '{(directory / (name + '.parquet')).as_posix()}'")
    names = [c[0] for c in cursor.description]
    return [dict(zip(names, row)) for row in cursor.fetchall()]
