"""The durable usage counts: same behaviour as the in-memory store, kept over a restart, and exact when several writers race.

Every store test runs on SQLite, and on PostgreSQL too when ANALYTICS_TEST_POSTGRES_URL points at a disposable server."""

from __future__ import annotations

import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from alembic import command
from alembic.config import Config
from reference_stack.stack import SERVICE_ROOT
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import SQLAlchemyError

from app.runtime.pilot_wiring import build_pilot_runtime, migrate
from app.runtime.usage_limits import (
    MODEL_SPEND_EXHAUSTED,
    RATE_LIMITED_PERSON,
    Charge,
    InMemoryUsageStore,
    UsageLimiter,
    UsageLimitExceeded,
    UsageLimits,
)
from app.runtime.usage_store import USAGE_COUNTS, SqlUsageStore

ADMIN_URL = os.environ.get("ANALYTICS_TEST_POSTGRES_URL")
HOUR, DAY = 3_600, 86_400
NOW = 10.0 * DAY


@pytest.fixture(params=["sqlite", pytest.param("postgresql", marks=pytest.mark.skipif(not ADMIN_URL, reason="needs ANALYTICS_TEST_POSTGRES_URL"))])
def url(request, tmp_path):
    if request.param == "sqlite":
        target = f"sqlite:///{tmp_path / 'usage.db'}"
        migrate(target)
        yield target
        return
    name = f"usage_{uuid.uuid4().hex[:10]}"
    admin = create_engine(ADMIN_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.execute(text(f'CREATE DATABASE "{name}"'))
    target = ADMIN_URL.rsplit("/", 1)[0] + f"/{name}"
    migrate(target)
    yield target
    with admin.connect() as connection:
        connection.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))
    admin.dispose()


@pytest.fixture
def store(url):
    return SqlUsageStore(create_engine(url))


def refused(call) -> str:
    with pytest.raises(UsageLimitExceeded) as caught:
        call()
    return caught.value.code


def test_the_migration_matches_the_code_and_can_be_undone(tmp_path, monkeypatch):
    target = f"sqlite:///{tmp_path / 'm.db'}"
    monkeypatch.setenv("ANALYTICS_CONTROL_DB_URL", target)
    config = Config(str(SERVICE_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(SERVICE_ROOT / "alembic"))
    command.upgrade(config, "head")
    found = inspect(create_engine(target))
    assert {c["name"] for c in found.get_columns("usage_counts")} == {c.name for c in USAGE_COUNTS.columns}
    assert found.get_pk_constraint("usage_counts")["constrained_columns"] == [c.name for c in USAGE_COUNTS.primary_key.columns]
    command.downgrade(config, "0015_connect_warm_up")
    assert "usage_counts" not in inspect(create_engine(target)).get_table_names()


def test_the_counts_survive_a_restart(url):
    def started() -> UsageLimiter:  # a new process: new engine, new store, new limiter
        return UsageLimiter(store=SqlUsageStore(create_engine(url)), defaults=UsageLimits(questions_per_person=2, model_calls_per_tenant=1),
                            clock=lambda: NOW)

    started().admit_question("t1", "ana")
    started().admit_question("t1", "ana")
    assert refused(lambda: started().admit_question("t1", "ana")) == RATE_LIMITED_PERSON
    started().charge_model_call("t1", 100)
    assert refused(lambda: started().charge_model_call("t1", 100)) == MODEL_SPEND_EXHAUSTED


def test_it_gives_the_same_answers_as_the_in_memory_store(store):
    memory = InMemoryUsageStore()
    a, b = Charge("a", HOUR, 3), Charge("b", HOUR, 4, 2)
    steps = [((a, b), NOW), ((a, b), NOW + 1), ((a, b), NOW + 2), ((a,), NOW + 3), ((a,), NOW + 4), ((Charge("big", DAY, 5, 6),), NOW),
             ((Charge("a", DAY, 1),), NOW), ((a, b), NOW + HOUR), ((b, a), NOW + HOUR), ((b,), NOW + HOUR)]
    for charges, now in steps:
        assert store.try_consume(charges, now) == memory.try_consume(charges, now), (charges, now)
        for key, window in (("a", HOUR), ("b", HOUR), ("a", DAY), ("big", DAY)):
            assert store.used(key, window, now) == memory.used(key, window, now), (key, window, now)


def test_a_refused_request_adds_nothing_even_when_its_first_charge_fits(store):
    first, full = Charge("person", HOUR, 5), Charge("tenant", HOUR, 1)
    assert store.try_consume((full,), NOW) is None
    assert store.try_consume((first, full), NOW) == full
    assert store.used("person", HOUR, NOW) == 0 and store.used("tenant", HOUR, NOW) == 1


def test_a_process_whose_clock_is_behind_does_not_hand_back_allowance(store):
    charge = Charge("k", HOUR, 2)
    assert store.try_consume((charge,), NOW + HOUR) is None  # the process ahead has started the next window
    assert store.try_consume((charge,), NOW + HOUR - 1) is None
    assert store.try_consume((charge,), NOW + HOUR) == charge
    assert store.used("k", HOUR, NOW + HOUR) == 2


def test_a_new_window_reuses_the_row(url, store):
    for hour in range(5):
        store.try_consume((Charge("k", HOUR, 1),), NOW + hour * HOUR)
    with create_engine(url).connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM usage_counts")).scalar() == 1


def test_racing_writers_never_pass_the_limit(url):
    stores = [SqlUsageStore(create_engine(url)) for _ in range(4)]  # separate engines, as separate processes have
    tenant = Charge("tenant", HOUR, 25)

    def ask(n: int) -> bool:
        return stores[n % 4].try_consume((Charge(f"person-{n % 3}", HOUR, 100), tenant), NOW) is None

    with ThreadPoolExecutor(8) as pool:
        admitted = sum(pool.map(ask, range(60)))
    assert admitted == 25 == stores[0].used("tenant", HOUR, NOW)
    assert sum(stores[0].used(f"person-{p}", HOUR, NOW) for p in range(3)) == 25  # refused requests took nothing from the person counts


def test_without_its_table_a_question_is_not_admitted(tmp_path):
    usage = UsageLimiter(store=SqlUsageStore(create_engine(f"sqlite:///{tmp_path / 'empty.db'}")))
    with pytest.raises(SQLAlchemyError):
        usage.admit_question("t1", "ana")


def test_the_deployed_wiring_counts_in_the_control_database(tmp_path):
    control = f"sqlite:///{tmp_path / 'control.db'}"
    settings = SimpleNamespace(
        ENV="prod", ANALYTICS_CONTROL_DB_URL=control, ANALYTICS_DB_URL=f"sqlite:///{tmp_path / 'warehouse.db'}", ANALYTICS_MIGRATE_ON_START=True,
        ANALYTICS_SEMANTIC_REGISTRY_PATH=str(SERVICE_ROOT / "semantic_registry"), ANALYTICS_V2_CONTRACTS="sales-core@v1",
        ANALYTICS_LEASE_SECONDS=120, ANALYTICS_MIN_COHORT=None, ANALYTICS_REVIEW_COST_THRESHOLD=1e9, ANALYTICS_RUN_MAX_COST_UNITS=1e9,
        ANALYTICS_EXECUTION_MAX_COST_UNITS=1e9, ANALYTICS_RUN_ID_KEY="k" * 32, ANALYTICS_USAGE_LIMITS='{"default": {"questions_per_person": 1}}',
    )

    def started() -> UsageLimiter:
        usage = build_pilot_runtime(settings, model_factory=lambda _rid: None, verifier=object()).governed.usage
        usage.clock = lambda: NOW  # an hour boundary between the two starts must not reset the count
        return usage

    started().admit_question("t1", "ana")
    assert refused(lambda: started().admit_question("t1", "ana")) == RATE_LIMITED_PERSON
