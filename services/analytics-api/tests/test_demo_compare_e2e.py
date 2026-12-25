"""Compare-periods in the public demo, end to end: the real demo routes, governed runtime and recipe on the certified sales-demo contract.

The pilot serves the demo from Postgres; DuckDB stands in here over the same generated rows as
infra/terraform/azure-analytics-pilot/bootstrap.sql. The run budget and review threshold are raised because DuckDB's cost estimate for a
file is not Postgres's; the pilot's own limits are unchanged. The arithmetic is checked against a key computed outside the product.
"""

from __future__ import annotations

import time
from decimal import Decimal

import duckdb
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from reference_stack.stack import SERVICE_ROOT, build_stack

from app.api_v2 import V2Runtime
from app.compiler import DuckDBCompilerAdapter
from app.compiler.service import CertifiedIntentCompiler
from app.config import Settings
from app.context.registry_context import CertifiedContracts, context_from_contract
from app.demo import build_demo_router
from app.execution import DuckDBGateway
from app.runtime.evidence_store import EvidenceStore
from app.runtime.pilot_wiring import GovernedRuntime
from app.semantic_registry import SemanticRegistry
from packages.platform_contracts.analytics_intent import AnalyticalIntent

REGISTRY = SERVICE_ROOT / "semantic_registry"
VISITOR = "visitor-1234567890abcdef"
DEMO = "/api/v2/demo"


class MarchRevenue:
    """Stands in for the model: reads every question as total revenue in March 2024."""

    def __init__(self, request_id: str) -> None:
        self.request_id = request_id

    def complete_json(self, *, prompt: str, schema: dict, max_tokens: int) -> dict:
        return AnalyticalIntent.model_validate({
            "query_id": self.request_id, "tenant_id": "tenant-demo", "dataset_id": "orders",
            "semantic_contract": {"contract_id": "sales-demo", "contract_version": "v1"}, "metrics": [{"metric_id": "revenue"}],
            "time_range": {"dimension_id": "created_at", "start": "2024-03-01T00:00:00Z", "end": "2024-04-01T00:00:00Z", "inclusive_end": False},
            "limit": 1,
        }).model_dump(mode="json")


@pytest.fixture()
def demo(tmp_path):
    lake = tmp_path / "lake"
    lake.mkdir()
    parquet = lake / "demo_sales_orders.parquet"
    duckdb.connect().execute(f"""COPY (SELECT 'd' || i AS id, CAST(round(20 + (i * 37) % 480, 2) AS DECIMAL(12,2)) AS amount,
        CASE WHEN i % 7 = 0 THEN 'refunded' WHEN i % 5 = 0 THEN 'pending' ELSE 'paid' END AS status,
        TIMESTAMPTZ '2024-01-01 00:00:00+00' + to_seconds((i * 1579) % 31622400) AS created_at
        FROM range(1, 20001) r(i)) TO '{parquet.as_posix()}' (FORMAT PARQUET)""")
    document = SemanticRegistry(REGISTRY).get_certified("sales-demo", "v1")
    stack = build_stack("duckdb", tmp_path / "control")
    runtime = GovernedRuntime(
        control=stack.control, evidence=EvidenceStore(stack.control.engine),
        gateway=DuckDBGateway({"demo_sales_orders": parquet}, allowed_root=lake),
        compiler=CertifiedIntentCompiler(REGISTRY, DuckDBCompilerAdapter()), contracts=CertifiedContracts([document]),
        contexts={"tenant-demo": context_from_contract(document)}, model_factory=MarchRevenue,
        review_threshold=1e9, max_cost_units=1e9,
    )
    settings = Settings(ANALYTICS_DEMO_ENABLED=True, ANALYTICS_DEMO_TENANT="tenant-demo",
                        ANALYTICS_DEMO_PER_ADDRESS_HOURLY=10, ANALYTICS_DEMO_GLOBAL_DAILY=100)
    app = FastAPI()
    app.include_router(build_demo_router(V2Runtime(service=runtime.service(), recipes=runtime.recipe_service()), lambda: None, settings))
    return TestClient(app), parquet


def headers(key: str, visitor: str = VISITOR) -> dict[str, str]:
    return {"X-Demo-Visitor": visitor, "X-Forwarded-For": "203.0.113.7", "Idempotency-Key": key}


def ask(client) -> str:
    body = client.post(f"{DEMO}/analyze", json={"request_text": "Revenue in March 2024"}, headers=headers("demo-e2e-ask-01")).json()
    for _ in range(50):
        if body["state"] != "running":
            break
        time.sleep(0.1)
        body = client.get(f"{DEMO}/runs/{body['run_id']}", headers=headers("demo-e2e-ask-01")).json()
    assert body["state"] == "terminal" and body["outcome"]["outcome"] == "answer", body
    return body["run_id"]


def by_status(parquet, start: str, end: str) -> dict[str, Decimal]:
    rows = duckdb.connect().execute(
        f"SELECT status, sum(amount) FROM read_parquet('{parquet.as_posix()}') "
        f"WHERE created_at >= TIMESTAMPTZ '{start} 00:00:00+00' AND created_at < TIMESTAMPTZ '{end} 00:00:00+00' GROUP BY 1"
    ).fetchall()
    return {status: Decimal(str(value)) for status, value in rows}


def test_a_visitor_compares_their_own_answer_and_the_pieces_match_an_independent_key(demo):
    client, parquet = demo
    run_id = ask(client)
    plan = client.post(f"{DEMO}/recipes/compare-periods/plan", json={"run_id": run_id}, headers=headers("demo-e2e-plan-01")).json()
    assert plan["steps"] == 3 and [d["dimension_id"] for d in plan["dimensions"]] == ["status"]

    response = client.post(f"{DEMO}/recipes/compare-periods", json={"run_id": run_id}, headers=headers("demo-e2e-cmp-01"))
    assert response.status_code == 200, response.text
    out = response.json()
    current, previous = by_status(parquet, "2024-03-01", "2024-04-01"), by_status(parquet, "2024-02-01", "2024-03-01")
    assert Decimal(out["current"]["value"]) == sum(current.values()) and Decimal(out["previous"]["value"]) == sum(previous.values())
    assert Decimal(out["change"]) == sum(current.values()) - sum(previous.values())
    (status,) = out["breakdowns"]
    moved = {m["value"]: Decimal(m["change"]) for m in status["movers"]}
    assert moved == {s: current[s] - previous.get(s, Decimal(0)) for s in current}
    assert sum(moved.values()) + Decimal(status["other"]["change"]) == Decimal(out["change"])  # the waterfall's pieces add up


def test_another_visitor_cannot_compare_someone_elses_answer(demo):
    client, _ = demo
    run_id = ask(client)
    other = client.post(f"{DEMO}/recipes/compare-periods", json={"run_id": run_id},
                        headers=headers("demo-e2e-cmp-02", visitor="visitor-zzzzzzzzzzzzzzzz"))
    assert other.status_code == 403 and other.json()["detail"]["code"] == "not_run_requester"
