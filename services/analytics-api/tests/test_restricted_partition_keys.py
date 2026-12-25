"""WP-G2, policy P1 (`restricted_ids_as_partition_keys`): a restricted person id as an operator's hidden entity, never shown, at least 10 people a group.

Each question goes through the governed runtime end to end on DuckDB with the local stand-in model (`reference_stack/e2e_duckdb.py`): recorded intent,
echo and coverage, policy and cost, the compiler, the read-only gateway, the executor's suppression of small groups, the result checks and the
evidence. Expected values are worked out in plain Python from the same synthetic rows, never through the compiler.

The synthetic shop: 39 customers. Customer ids are held in a column whose physical name (`shopper_key`) is never the id or the display name, so a
leak of the physical name is visible. Regions and first months are chosen so one group has 20 people, one exactly 10 and one 9:

    North: 20 customers, first order in January;  East: 10, first in February;  South: 9, first in March.

The contract is an evaluation fixture (the harness sets it certified in a temporary copy only); nothing here certifies a contract.
"""

from __future__ import annotations

import random
from collections import defaultdict
from datetime import datetime
from decimal import Decimal

import duckdb
import pytest
from reference_stack import e2e_duckdb as e

from app.compiler.adapter import DuckDBCompilerAdapter
from app.compiler.postgres import CompilationError
from app.compiler.restricted_keys import MIN_PEOPLE_PER_GROUP, POLICY_ENTRY, SUPPRESSED_REASON, suppress_small_groups
from app.execution.gateway import ExecutionResult
from packages.platform_contracts.analytics_intent import AnalyticalIntent
from packages.platform_contracts.semantic import SemanticRegistryDocument

PHYSICAL = "shopper_key"
CONTRACT = {"contract_id": "shop", "contract_version": "draft-1"}
GROUPS = {"North": (20, 1), "East": (10, 2), "South": (9, 3)}  # region: (customers, first month)
MONTH = {"dimension_id": "order_date", "time_granularity": "month"}


def _orders() -> list[tuple]:
    """(order id, customer, order time, region). A customer orders in its first month, then in each later month up to June with chance 0.6, one or
    two orders a month."""
    pick = random.Random(20261210)
    rows, n = [], 0
    for region, (count, first) in GROUPS.items():
        for i in range(count):
            customer = f"{region[0]}{i:02d}"
            for month in range(first, 7):
                if month != first and pick.random() >= 0.6:
                    continue
                for day in range(1, 2 + pick.randrange(2)):
                    n += 1
                    rows.append((f"o{n}", customer, datetime(2024, month, day * 10), region))
    return rows


ORDERS = _orders()


def contract() -> dict:
    owner = ["team"]
    fields = [
        {"id": "orders.order_id", "dataset_id": "order_lines", "physical_name": "order_id", "data_type": "string"},
        {"id": "orders.customer", "dataset_id": "order_lines", "physical_name": PHYSICAL, "data_type": "string", "classification": "restricted"},
        {"id": "orders.order_ts", "dataset_id": "order_lines", "physical_name": "order_ts", "data_type": "timestamp"},
        {"id": "orders.region", "dataset_id": "order_lines", "physical_name": "region", "data_type": "string"},
    ]
    return {
        "contract_version": "v2", "id": "shop", "tenant_id": "tenant-a", "domain": "shop", "version": "draft-1",
        "owners": [{"id": "team", "display_name": "Team", "owner_type": "team"}],
        "datasets": [{"id": "order_lines", "display_name": "order lines", "source_asset_id": "orders", "physical_name": "orders", "description": "order lines",
                      "owner_ids": owner}],
        "fields": fields,
        "dimensions": [
            {"id": "customer", "dataset_id": "order_lines", "field_id": "orders.customer", "dimension_type": "categorical", "display_name": "Customer", "owner_ids": owner},
            {"id": "order_date", "dataset_id": "order_lines", "field_id": "orders.order_ts", "dimension_type": "temporal", "display_name": "Day", "owner_ids": owner},
            {"id": "region", "dataset_id": "order_lines", "field_id": "orders.region", "dimension_type": "categorical", "display_name": "Region", "owner_ids": owner},
        ],
        "metrics": [
            {"id": "order_count", "dataset_id": "order_lines", "aggregation": "count", "display_name": "Orders", "grain": {"kind": "row", "key_field_ids": ["orders.order_id"]},
             "certification": "certified", "owner_ids": owner},
            {"id": "purchase_frequency", "dataset_id": "order_lines", "aggregation": "per_entity", "display_name": "Purchase frequency",
             "grain": {"kind": "row", "key_field_ids": ["orders.order_id"]}, "certification": "certified", "owner_ids": owner,
             "per_entity": {"entity_field_id": "orders.customer", "inner_aggregation": "count", "outer_aggregation": "average"}},
        ],
    }


def reply(metrics, group_by, analysis=None, **extra):
    return {"dataset_id": "order_lines", "semantic_contract": CONTRACT, "metrics": [{"metric_id": m} for m in metrics],
            "group_by": [g if isinstance(g, dict) else {"dimension_id": g} for g in group_by], **({"analysis": analysis} if analysis else {}),
            "limit": 1000, **extra}


CASES = {
    "retention": ("What share of each customer cohort still orders each month after the first month?",
                  reply(["order_count"], ["customer", MONTH], {"operator": "cohort_retention", "entity_dimension_id": "customer", "order_dimension_id": "order_date"})),
    "per_customer": ("What is the purchase frequency by region?", reply(["purchase_frequency"], ["region"])),
    "streaks": ("How many customers had orders in at least 2 consecutive months by region?",
                reply(["order_count"], ["region", "customer", MONTH],
                      {"operator": "consecutive_periods", "entity_dimension_id": "customer", "order_dimension_id": "order_date", "min_run": 2})),
    "group_by_customer": ("What are the orders by customer?", reply(["order_count"], ["customer"])),
}


@pytest.fixture(scope="module")
def shop(tmp_path_factory):
    directory = tmp_path_factory.mktemp("shop")
    con = duckdb.connect()
    con.execute(f"CREATE TABLE orders (order_id VARCHAR, {PHYSICAL} VARCHAR, order_ts TIMESTAMP, region VARCHAR)")
    con.executemany("INSERT INTO orders VALUES (?, ?, ?, ?)", ORDERS)
    path = directory / "orders.parquet"
    con.execute(f"COPY orders TO '{path.as_posix()}' (FORMAT PARQUET)")
    document = SemanticRegistryDocument.model_validate({"lifecycle": "draft", "contract": contract()})
    cases = tuple(e.Case(case_id, question, "answer") for case_id, (question, _) in CASES.items())
    dataset = e.Dataset("shop", document, {"orders": path}, cases, certified_by_owner=False)
    env = e.Env(dataset, directory / "work", {case_id: r for case_id, (_, r) in CASES.items()}, cost_cap=1e9)
    return env, dataset, document


def _ask(shop, case_id):
    env, dataset, _ = shop
    return env.ask(next(c for c in dataset.cases if c.id == case_id))["outcome"]


def _active() -> dict[str, set[int]]:
    """Customer -> the months (1..6) with any order."""
    months: dict[str, set[int]] = defaultdict(set)
    for _, customer, ts, _ in ORDERS:
        months[customer].add(ts.month)
    return months


def _region(customer: str) -> str:
    return next(r for r in GROUPS if r[0] == customer[0])


def _close(a, b) -> bool:
    return abs(Decimal(str(a)) - Decimal(str(b))) < Decimal("1e-9")


# ---- what is allowed --------------------------------------------------------------------------------------------------------------------------


def test_retention_by_month_equals_the_plain_python_key_and_the_cohort_of_9_is_left_out(shop):
    outcome = _ask(shop, "retention")
    assert outcome["outcome"] == "answer", outcome
    assert outcome["result"]["columns"] == ["analysis_0", "analysis_1", "analysis_2"]  # cohort, offset, share: no customer, no count
    cohorts: dict[int, set[str]] = defaultdict(set)
    active = _active()
    for customer, months in active.items():
        cohorts[min(months)].add(customer)
    key = {}
    for start, people in cohorts.items():
        if len(people) < MIN_PEOPLE_PER_GROUP:
            continue
        for month in range(start, 7):
            still = sum(1 for c in people if month in active[c])
            if still >= MIN_PEOPLE_PER_GROUP:  # a cell with 1 to 9 retained is left out too, though only its share is shown
                key[(start, month - start)] = Decimal(still) / Decimal(len(people))
    assert {len(p) for p in cohorts.values()} == {20, 10, 9}
    got = {(int(str(row[0])[5:7]), int(row[1])): row[2] for row in outcome["result"]["rows"]}
    assert set(got) == set(key) and all(_close(got[k], key[k]) for k in key)
    assert {start for start, _ in got} == {1, 2}  # January (20) and February (exactly 10) are shown; March (9) is not
    assert any(start == 1 and offset > 0 for start, offset in got)  # a later month with at least 10 retained is still shown
    assert any(SUPPRESSED_REASON in note for note in outcome["assumptions"]), outcome["assumptions"]
    assert "ada_people" not in repr(outcome)


def test_per_customer_metric_by_region_shows_the_group_of_10_and_suppresses_the_group_of_9(shop):
    outcome = _ask(shop, "per_customer")
    assert outcome["outcome"] == "answer", outcome
    orders: dict[str, int] = defaultdict(int)
    for _, customer, _, _ in ORDERS:
        orders[customer] += 1
    key: dict[str, list[int]] = defaultdict(list)
    for customer, n in orders.items():
        key[_region(customer)].append(n)
    got = {row[0]: row[1] for row in outcome["result"]["rows"]}
    assert set(got) == {"North", "East"}  # 20 and exactly 10 shown; South, with 9, is left out
    assert all(_close(got[r], Decimal(sum(key[r])) / len(key[r])) for r in got)
    assert outcome["result"]["columns"] == ["dimension_0", "metric_0"]
    assert any(SUPPRESSED_REASON in note for note in outcome["assumptions"])


def test_consecutive_months_over_a_restricted_id_counts_people_and_never_lists_them(shop):
    outcome = _ask(shop, "streaks")
    assert outcome["outcome"] == "answer", outcome
    assert outcome["result"]["columns"] == ["dimension_0", "analysis_0"]
    key: dict[str, int] = defaultdict(int)
    for customer, months in _active().items():
        if any(m in months and m + 1 in months for m in range(1, 6)):
            key[_region(customer)] += 1
    got = {row[0]: int(row[1]) for row in outcome["result"]["rows"]}
    shown = {r: n for r, (size, _) in GROUPS.items() if (n := key.get(r, 0)) >= MIN_PEOPLE_PER_GROUP or (n == 0 and size >= MIN_PEOPLE_PER_GROUP)}
    assert got == shown and key["East"] < MIN_PEOPLE_PER_GROUP  # East: fewer than 10 of its 10 had a run, so it is left out
    assert "counted, never shown" in outcome["evidence"]["analysis"]
    assert any(SUPPRESSED_REASON in note for note in outcome["assumptions"]), outcome["assumptions"]
    assert "ada_people" not in repr(outcome)


# ---- what stays refused -----------------------------------------------------------------------------------------------------------------------


def test_grouping_by_the_customer_is_still_refused(shop):
    outcome = _ask(shop, "group_by_customer")
    assert outcome["outcome"] == "refuse" and outcome["reason_code"] == "policy_restricted", outcome


def _intent(raw):
    return AnalyticalIntent.model_validate({**raw, "query_id": "q", "tenant_id": "tenant-a"})


@pytest.mark.parametrize("raw", [
    reply(["order_count"], ["customer"]),  # a plain grouping
    reply(["order_count"], ["region"], filters=[{"field_id": "orders.customer", "operator": "equals", "values": ["N01"]}]),  # a filter
    reply(["order_count"], ["customer", "region"], {"operator": "rank", "metric_id": "order_count"}),  # an operator that would return it
    reply(["order_count"], ["customer", MONTH], {"operator": "share_of_total", "metric_id": "order_count", "partition_dimension_id": "customer"}),
    reply(["purchase_frequency"], ["region"], {"operator": "rank", "metric_id": "purchase_frequency"}),  # an operator over a per-person metric
    reply(["purchase_frequency", "order_count"], ["region"]),  # a per-person metric beside another, where the count cannot follow
], ids=["group", "filter", "rank", "share-partition", "rank-per-person", "two-metrics"])
def test_every_other_use_of_the_restricted_id_is_refused(raw):
    from packages.platform_contracts.semantic import SemanticContract

    with pytest.raises(CompilationError) as error:
        DuckDBCompilerAdapter().compile(_intent(raw), SemanticContract.model_validate(contract()))
    assert error.value.code == "restricted_field"


def test_sorting_by_the_hidden_entity_is_refused():
    from packages.platform_contracts.semantic import SemanticContract

    raw = reply(["order_count"], ["customer", MONTH], {"operator": "cohort_retention", "entity_dimension_id": "customer", "order_dimension_id": "order_date"},
                sort=[{"target_kind": "dimension", "target_id": "customer"}])
    with pytest.raises(CompilationError, match="does not return customer"):
        DuckDBCompilerAdapter().compile(_intent(raw), SemanticContract.model_validate(contract()))


def test_the_standard_path_still_cannot_name_the_restricted_column(shop):
    from app.runtime.standard_answers import check_columns, restricted_columns

    _, _, document = shop
    hidden = restricted_columns([document])
    assert PHYSICAL in hidden
    with pytest.raises(Exception):
        check_columns(f"SELECT {PHYSICAL}, COUNT(*) FROM orders GROUP BY 1", hidden)


# ---- the key never leaks ----------------------------------------------------------------------------------------------------------------------


def test_prompts_evidence_and_results_never_hold_the_physical_name(shop):
    env, _, _ = shop
    outcomes = [_ask(shop, case_id) for case_id in ("retention", "per_customer", "streaks")]
    assert env.prompts, "no prompt was captured, so this would prove nothing"
    for case_id, prompt in env.prompts.items():
        assert PHYSICAL not in prompt, case_id
    assert '"dimension_id":"customer"' in env.prompts["retention"] and '"entity_only":true' in env.prompts["retention"]
    for outcome in outcomes:
        text = repr(outcome)
        assert PHYSICAL not in text
        assert not any(c[0] in "NES" and c[1:].isdigit() and len(c) == 3 for row in outcome["result"]["rows"] for c in map(str, row)), "a customer id was returned"
    assert "customer" in outcomes[0]["evidence"]["analysis"]  # the display name, lower-cased, is what the evidence names


# ---- the suppression step itself --------------------------------------------------------------------------------------------------------------


def test_the_executor_drops_groups_under_ten_and_the_count_column():
    result = ExecutionResult("duckdb", ("dimension_0", "metric_0", "ada_people"), (("a", 1, 9), ("b", 2, 10), ("c", 3, None)), 0)
    kept = suppress_small_groups(result)
    assert kept.columns == ("dimension_0", "metric_0") and kept.rows == (("b", 2),) and kept.suppressed_groups == 2
    plain = ExecutionResult("duckdb", ("dimension_0",), (("a",),), 0)
    assert suppress_small_groups(plain) is plain
    assert MIN_PEOPLE_PER_GROUP == 10 and POLICY_ENTRY == "restricted_ids_as_partition_keys"


# ---- the operator checks catch a wrong result -------------------------------------------------------------------------------------------------


def _check(raw, columns, rows):
    from app.execution.analysis_checks import check_analysis
    from packages.platform_contracts.semantic import SemanticContract

    blocked: list[str] = []
    name = check_analysis(columns, rows, _intent(raw), SemanticContract.model_validate(contract()), complete=True,
                          block=lambda code, _: blocked.append(code), warn=lambda *_: None)
    return name, blocked


RETENTION = reply(["order_count"], ["customer", MONTH], {"operator": "cohort_retention", "entity_dimension_id": "customer", "order_dimension_id": "order_date"})
STREAKS = CASES["streaks"][1]
JAN, FEB = datetime(2024, 1, 1), datetime(2024, 2, 1)


@pytest.mark.parametrize("rows", [
    [(JAN, 0, 1), (JAN, 1, 1.2)],  # a share above 1
    [(JAN, 0, 0.9), (JAN, 1, 0.5)],  # the cohort's own month not at 1
    [(JAN, 0, 1), (FEB, 1, 0.5)],  # a cohort (February) with a later month but not its own
    [(JAN, -1, 1)],  # a negative offset
    [(JAN, 0, 1), (JAN, 2, 0)],  # a zero share: an offset in which nobody was active has no row
])
def test_a_wrong_retention_result_fails_its_check(rows):
    assert _check(RETENTION, ("analysis_0", "analysis_1", "analysis_2"), rows) == ("analysis:cohort_retention", ["analysis_retention_wrong"])


def test_a_right_retention_result_and_people_counts_pass_and_a_wrong_count_fails():
    assert _check(RETENTION, ("analysis_0", "analysis_1", "analysis_2"), [(JAN, 0, 1), (JAN, 2, 0.25), (FEB, 0, 1)])[1] == []
    assert _check(STREAKS, ("dimension_0", "analysis_0"), [("North", 4), ("East", 0)]) == ("analysis:consecutive_periods:people", [])
    assert _check(STREAKS, ("dimension_0", "analysis_0"), [("North", 1.5)])[1] == ["analysis_run_wrong"]


def test_cohort_retention_over_an_entity_that_is_not_restricted_carries_no_people_count():
    from packages.platform_contracts.semantic import SemanticContract

    raw = reply(["order_count"], ["region", MONTH], {"operator": "cohort_retention", "entity_dimension_id": "region", "order_dimension_id": "order_date"})
    sql = DuckDBCompilerAdapter().compile(_intent(raw), SemanticContract.model_validate(contract())).sql
    assert "ada_people" not in sql and PHYSICAL not in sql
    with pytest.raises(ValueError, match="whole months, quarters or years"):
        _intent(reply(["order_count"], ["region", {"dimension_id": "order_date", "time_granularity": "week"}],
                      {"operator": "cohort_retention", "entity_dimension_id": "region", "order_dimension_id": "order_date"}))


# ---- the customer-data-plane agent applies the same suppression -------------------------------------------------------------------------------


def test_the_data_plane_agent_stores_and_serves_no_small_group_and_no_hidden_count(shop, tmp_path):
    """The agent runs a plan inside the customer's network and releases rows only to the requester. A per-person metric by region (20, 10 and 9
    customers): the stored and fetched result has no 9-person group and no `ada_people` column, and says one group was left out."""
    from reference_stack.fakes import ContractsProvider
    from test_ads064_data_plane import CREDENTIAL, DP_SECRET, KEY, LIMITS, Clock, _issuer_token

    from app.data_plane import ConnectionSpec, ControlPlaneClient, DataPlaneAgent, Scanner, VpcBoundary
    from app.data_plane.boundary import CONTROL_IN
    from app.execution import DuckDBGateway
    from app.security import IdentityResolver, InMemoryGroupDirectory, OIDCVerifier
    from app.security.secrets import InMemorySecretProvider

    _, dataset, draft = shop
    document = draft.model_copy(update={"lifecycle": "certified"})  # a test-only copy; nothing is certified
    directory = InMemoryGroupDirectory()
    directory.set_user("tenant-a", "requester", ("analyst",))
    clock = Clock()
    agent = DataPlaneAgent(
        connections={"warehouse-a": ConnectionSpec("tenant-a", "duckdb", "warehouse", lambda _: DuckDBGateway(dataset.sources, allowed_root=dataset.sources["orders"].parent))},
        secrets_provider=InMemorySecretProvider({("tenant-a", "warehouse"): (CREDENTIAL, "v1")}),
        contracts=ContractsProvider(document),
        compilers={"duckdb": DuckDBCompilerAdapter()},
        client_resolver=IdentityResolver(OIDCVerifier("https://dp.example", "data-plane", {"dp-key": DP_SECRET}, algorithms=("HS256",)), directory=directory),
        channel_key=KEY,
        clock=clock,
    )
    boundary = VpcBoundary(agent, channel_key=KEY, scanner=Scanner(), clock=clock)
    client = ControlPlaneClient(boundary, tenant_id="tenant-a", connection_alias="warehouse-a")
    intent = _intent(CASES["per_customer"][1])
    plan = DuckDBCompilerAdapter().compile(intent, document.contract)
    assert "ada_people" in plan.sql  # the hidden count is in the query, so the agent is what must drop it
    response = client.execute(run_id="run-g2", purpose="analytics", user_id="requester", plan=plan, intent=intent.model_dump(mode="json"),
                              contract_ref="shop@draft-1", limits=LIMITS)
    assert response.status == "ok", response.error_code
    assert response.columns == ("dimension_0", "metric_0") and response.row_count == 2
    assert response.validation.status in ("valid", "valid_with_warnings") and "shape_mismatch" not in response.validation.issue_codes
    fetched = boundary.fetch(response.delivery.handle_id, _issuer_token())
    assert fetched.columns == ("dimension_0", "metric_0")
    assert {row[0] for row in fetched.rows} == {"North", "East"}  # 20 and exactly 10 shown; South, with 9, is not
    assert fetched.suppressed_groups == 1
    # The compiled SQL sent to the data plane names physical columns by design; what comes back to the control plane never does.
    assert PHYSICAL not in boundary.log.text(CONTROL_IN) and "ada_people" not in boundary.log.text(CONTROL_IN)


# ---- the floor counts the people the shown number describes (owner's decision `streak_floor_reading_b`, 2026-12-12) ------------------------------


def _run_compiled(tmp_path, raw, orders):
    """Compiles `raw` over the shop contract, runs it on DuckDB over `orders` and applies the executor's suppression step."""
    from app.execution import DuckDBGateway
    from app.execution.gateway import ExecutionLimits
    from packages.platform_contracts.semantic import SemanticContract

    con = duckdb.connect()
    con.execute(f"CREATE TABLE orders (order_id VARCHAR, {PHYSICAL} VARCHAR, order_ts TIMESTAMP, region VARCHAR)")
    con.executemany("INSERT INTO orders VALUES (?, ?, ?, ?)", [(f"o{i}", *row) for i, row in enumerate(orders)])
    path = tmp_path / "orders.parquet"
    con.execute(f"COPY orders TO '{path.as_posix()}' (FORMAT PARQUET)")
    plan = DuckDBCompilerAdapter().compile(_intent(raw), SemanticContract.model_validate(contract()))
    assert "ada_people" in plan.sql
    return suppress_small_groups(DuckDBGateway({"orders": path}, allowed_root=tmp_path).execute(plan, limits=ExecutionLimits(max_rows=10_000)))


def _people(region, count, months):
    return [(f"{region}{i:02d}", datetime(2024, m, 5), region) for i in range(count) for m in months]


def test_the_streak_floor_counts_streakers_and_shows_a_zero_only_from_a_group_of_ten_or_more(tmp_path):
    orders = [
        *_people("A", 9, (1, 2)), *_people("a", 41, (1,)),  # A: 9 streakers in a group of 50 -> left out
        *_people("B", 10, (1, 2)), *_people("b", 40, (1,)),  # B: 10 streakers in a group of 50 -> shown
        *_people("C", 50, (1, 3)),  # C: nobody with 2 months in a row, a group of 50 -> 0 is shown
        *_people("D", 9, (1,)),  # D: nobody, a group of 9 -> left out
    ]
    orders = [(c, ts, c[0].upper()) for c, ts, _ in orders]
    result = _run_compiled(tmp_path, STREAKS, orders)
    assert result.columns == ("dimension_0", "analysis_0")
    assert {row[0]: int(row[1]) for row in result.rows} == {"B": 10, "C": 0}
    assert result.suppressed_groups == 2
    assert not any(value in (9, 41, 50) for row in result.rows for value in row[1:])  # no group size or hidden count is returned


def test_a_retention_cell_with_fewer_than_ten_retained_is_left_out(tmp_path):
    raw = reply(["order_count"], ["region", "customer", MONTH], {"operator": "cohort_retention", "entity_dimension_id": "customer", "order_dimension_id": "order_date"})
    orders = [
        *_people("X", 9, (1, 2)), *_people("x", 11, (1,)),  # X: a January cohort of 20; 9 still order in February -> that cell is left out
        *_people("Y", 10, (1, 2)), *_people("y", 2, (1,)),  # Y: a January cohort of 12; 10 still order in February -> shown
    ]
    orders = [(c, ts, c[0].upper()) for c, ts, _ in orders]
    result = _run_compiled(tmp_path, raw, orders)
    assert result.columns == ("dimension_0", "analysis_0", "analysis_1", "analysis_2")
    got = {(row[0], int(row[2])): Decimal(str(row[3])) for row in result.rows}
    assert set(got) == {("X", 0), ("Y", 0), ("Y", 1)}
    assert got[("X", 0)] == 1 and got[("Y", 0)] == 1 and _close(got[("Y", 1)], Decimal(10) / 12)
    assert result.suppressed_groups == 1
