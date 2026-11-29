"""Integration tests for transaction processing and incident simulation."""

# pylint: disable=redefined-outer-name

import asyncio
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import event, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import session as database_session
from app.database.models import Job, Order, Transaction
from app.database.repositories import (
    OrderRepository,
    SystemStateRepository,
    initialize_system_state,
)
from app.database.session import transaction
from app.environment.processor import (
    acknowledge_transaction,
    commit_transaction,
    process_job,
)
from app.environment.queue import claim_next_job
from app.scenarios.definitions import ScenarioType
from app.scenarios.simulator import ScenarioConflictError, inject_incident

BACKEND_DIR = Path(__file__).resolve().parents[1]


@pytest_asyncio.fixture
async def isolated_database(tmp_path, monkeypatch):
    """Create a migrated database isolated from development data."""
    database_path = tmp_path / "integration.db"
    database_url = f"sqlite+aiosqlite:///{database_path.as_posix()}"

    environment = {
        **os.environ,
        "DATABASE_URL": database_url,
    }

    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=BACKEND_DIR,
        env=environment,
        check=True,
        capture_output=True,
        text=True,
    )

    engine = create_async_engine(database_url)

    @event.listens_for(engine.sync_engine, "connect")
    def configure_sqlite(connection, _record):
        cursor = connection.cursor()

        try:
            cursor.execute("PRAGMA foreign_keys = ON")
            cursor.execute("PRAGMA busy_timeout = 5000")
            cursor.execute("PRAGMA journal_mode = WAL")
            cursor.execute("PRAGMA synchronous = FULL")
            cursor.execute("PRAGMA recursive_triggers = ON")
        finally:
            cursor.close()

    factory = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
    monkeypatch.setattr(database_session, "ASYNC_SESSION_FACTORY", factory)

    try:
        await initialize_system_state()
        yield factory
    finally:
        await engine.dispose()


async def seed_order(amount_cents=2500):
    """Create an order and job in the isolated database."""
    async with transaction() as session:
        order, job = await OrderRepository.create(session, amount_cents)
        return order.id, job.id


async def set_state(key, value):
    async with transaction() as session:
        await SystemStateRepository.set(session, key, value)


async def expire_lease(job_id):
    async with transaction() as session:
        job = await session.get(Job, job_id)

        job.lease_expires_at = (
            datetime.now(timezone.utc) - timedelta(seconds=60)
        ).isoformat(timespec="microseconds")


async def get_ledger_entries(factory):
    async with factory() as session:
        result = await session.scalars(select(Transaction))
        return list(result.all())


@pytest.mark.asyncio
async def test_concurrent_job_claiming(isolated_database):
    await seed_order()

    results = await asyncio.gather(*[claim_next_job() for _ in range(10)])
    successful = [lease for lease in results if lease is not None]

    assert len(successful) == 1
    assert successful[0].attempt == 1


@pytest.mark.asyncio
async def test_idempotent_transaction_retry(isolated_database):
    await seed_order()

    lease = await claim_next_job()
    assert lease is not None

    first = await commit_transaction(lease)
    second = await commit_transaction(lease)

    assert first is not None
    assert second is not None

    assert first.reused is False
    assert second.reused is True
    assert first.transaction_id == second.transaction_id

    assert await acknowledge_transaction(lease) is True

    entries = await get_ledger_entries(isolated_database)
    assert len(entries) == 1
    assert entries[0].amount_cents == 2500


@pytest.mark.asyncio
async def test_expired_lease_rejection(isolated_database):
    _, job_id = await seed_order()

    lease = await claim_next_job()
    assert lease is not None

    await expire_lease(job_id)

    assert await commit_transaction(lease) is None
    assert await acknowledge_transaction(lease) is False
    assert await get_ledger_entries(isolated_database) == []


@pytest.mark.asyncio
async def test_stale_lease_token_fencing(isolated_database):
    _, job_id = await seed_order()

    old_lease = await claim_next_job()
    assert old_lease is not None

    await expire_lease(job_id)

    async with transaction() as session:
        job = await session.get(Job, job_id)
        job.status = "queued"
        job.lease_token = None
        job.lease_expires_at = None

    new_lease = await claim_next_job()
    assert new_lease is not None
    assert old_lease.lease_token != new_lease.lease_token
    assert new_lease.attempt == 2

    assert await commit_transaction(old_lease) is None
    assert await acknowledge_transaction(old_lease) is False
    assert await process_job(new_lease) is True

    entries = await get_ledger_entries(isolated_database)
    assert len(entries) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE transactions SET amount_cents = 1",
        "DELETE FROM transactions",
        (
            "INSERT OR REPLACE INTO transactions "
            "(id, order_id, idempotency_key, amount_cents, "
            "status, committed_at) "
            "SELECT :replacement_id, order_id, idempotency_key, "
            "1, status, committed_at FROM transactions"
        ),
    ],
    ids=["update", "delete", "replace"],
)
async def test_immutable_ledger(isolated_database, statement):
    await seed_order()

    lease = await claim_next_job()
    assert lease is not None
    assert await process_job(lease) is True
    before = await get_ledger_entries(isolated_database)

    parameters = {}

    if ":replacement_id" in statement:
        parameters["replacement_id"] = str(uuid4())

    with pytest.raises(IntegrityError, match="Committed transaction ledger"):
        async with transaction() as session:
            await session.execute(text(statement), parameters)

    after = await get_ledger_entries(isolated_database)

    assert len(after) == 1
    assert after[0].id == before[0].id
    assert after[0].amount_cents == 2500


@pytest.mark.asyncio
async def test_kill_switch_blocks_claiming(isolated_database):
    await seed_order()
    await set_state("kill_switch", "true")
    assert await claim_next_job() is None


@pytest.mark.asyncio
async def test_kill_switch_blocks_commit(isolated_database):
    await seed_order()

    lease = await claim_next_job()
    assert lease is not None
    await set_state("kill_switch", "true")
    assert await commit_transaction(lease) is None
    assert await get_ledger_entries(isolated_database) == []


@pytest.mark.asyncio
async def test_kill_switch_blocks_acknowledgement(isolated_database):
    order_id, _ = await seed_order()

    lease = await claim_next_job()
    assert lease is not None

    committed = await commit_transaction(lease)
    assert committed is not None
    await set_state("kill_switch", "true")
    assert await acknowledge_transaction(lease) is False

    entries = await get_ledger_entries(isolated_database)
    assert len(entries) == 1

    async with isolated_database() as session:
        order = await session.get(Order, order_id)
        assert order.status == "pending"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "scenario,queued,processing,committed,enabled",
    [
        (ScenarioType.DEAD_WORKER, 10, 0, 0, False),
        (ScenarioType.STALE_JOB_LOCK, 0, 10, 0, True),
        (ScenarioType.LOST_ACKNOWLEDGEMENT, 0, 10, 10, True),
        (ScenarioType.COMPOUND_INCIDENT, 4, 6, 3, False),
    ],
    ids=[
        "dead-worker",
        "stale-job-lock",
        "lost-acknowledgement",
        "compound-incident",
    ],
)
async def test_incident_scenarios(
    isolated_database, scenario, queued, processing, committed, enabled
):
    incident = await inject_incident(scenario, order_count=10)

    assert incident["status"] == "open"
    assert incident["affected_orders"] == 10
    assert incident["expected_amount_cents"] == 21250
    assert incident["worker_enabled"] is enabled

    async with isolated_database() as session:
        orders = list((await session.scalars(select(Order))).all())
        jobs = list((await session.scalars(select(Job))).all())
        entries = list((await session.scalars(select(Transaction))).all())

        assert len(orders) == 10
        assert len(jobs) == 10
        assert len(entries) == committed
        assert all(order.status == "pending" for order in orders)
        assert sum(job.status == "queued" for job in jobs) == queued
        assert sum(job.status == "processing" for job in jobs) == processing

        for job in jobs:
            if job.status == "processing":
                assert job.lease_token is not None
                expires_at = datetime.fromisoformat(job.lease_expires_at)
                assert expires_at < datetime.now(timezone.utc)

        amounts = {order.id: order.amount_cents for order in orders}

        for entry in entries:
            assert entry.amount_cents == amounts[entry.order_id]
            assert entry.idempotency_key == f"order:{entry.order_id}"

        worker_enabled = await SystemStateRepository.get(session, "worker_enabled")
        assert worker_enabled == ("true" if enabled else "false")


@pytest.mark.asyncio
async def test_duplicate_incident_prevention(isolated_database):
    await inject_incident(ScenarioType.DEAD_WORKER, order_count=10)

    with pytest.raises(ScenarioConflictError):
        await inject_incident(ScenarioType.COMPOUND_INCIDENT, order_count=10)

    async with isolated_database() as session:
        orders = await session.scalars(select(Order))
        assert len(orders.all()) == 10


@pytest.mark.asyncio
async def test_incident_blocked_by_kill_switch(isolated_database):
    await set_state("kill_switch", "true")

    with pytest.raises(ScenarioConflictError):
        await inject_incident(ScenarioType.DEAD_WORKER, order_count=10)

    async with isolated_database() as session:
        orders = await session.scalars(select(Order))
        assert len(orders.all()) == 0
