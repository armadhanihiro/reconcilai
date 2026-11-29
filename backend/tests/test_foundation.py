"""Validate the database foundation and transaction integrity."""

# pylint: disable=redefined-outer-name

import pytest
import pytest_asyncio
from sqlalchemy import event, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.sql.functions import count

from app.database.audit import append_event
from app.database.base import Base
from app.database.models import AuditEvent, Job, Order, Transaction
from app.database.repositories import OrderRepository


@pytest_asyncio.fixture
async def session_factory(tmp_path):
    """Provide an isolated database for each test."""
    database_path = tmp_path / "test_reconcilai.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{database_path.as_posix()}")

    @event.listens_for(engine.sync_engine, "connect")
    def configure_test_database(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys = ON")
        finally:
            cursor.close()

    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)

    factory = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)

    try:
        yield factory
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_order_and_job_creation(session_factory):
    """An order must have exactly one corresponding job."""
    async with session_factory.begin() as session:
        order, job = await OrderRepository.create(session, 1500)

        assert order.id is not None
        assert order.amount_cents == 1500
        assert order.status == "pending"
        assert job.order_id == order.id
        assert job.status == "queued"
        assert job.attempts == 0

    async with session_factory() as session:
        assert await session.scalar(select(count()).select_from(Order)) == 1
        assert await session.scalar(select(count()).select_from(Job)) == 1


@pytest.mark.asyncio
async def test_atomic_rollback(session_factory):
    """Orders, jobs, and audit events must roll back together."""
    with pytest.raises(RuntimeError, match="Simulated failure"):
        async with session_factory.begin() as session:
            order, job = await OrderRepository.create(session, 2500)
            await append_event(
                session,
                "order_created",
                {
                    "order_id": order.id,
                    "job_id": job.id,
                },
            )

            raise RuntimeError("Simulated failure")

    async with session_factory() as session:
        for model in (Order, Job, AuditEvent):
            result = await session.scalar(select(count()).select_from(model))
            assert result == 0


@pytest.mark.asyncio
async def test_duplicate_transaction_rejected(session_factory):
    """An order cannot have two committed transactions."""
    async with session_factory.begin() as session:
        order, _ = await OrderRepository.create(session, 3000)
        order_id = order.id
        session.add(
            Transaction(
                order_id=order_id,
                idempotency_key=f"order:{order_id}",
                amount_cents=3000,
                status="committed",
            )
        )

    with pytest.raises(IntegrityError):
        async with session_factory.begin() as session:
            session.add(
                Transaction(
                    order_id=order_id,
                    idempotency_key=f"duplicate:{order_id}",
                    amount_cents=3000,
                    status="committed",
                )
            )

    async with session_factory() as session:
        assert await session.scalar(select(count()).select_from(Transaction)) == 1


@pytest.mark.asyncio
async def test_invalid_order_amount_rejected(session_factory):
    """The database must reject negative transaction amounts."""
    with pytest.raises(IntegrityError):
        async with session_factory.begin() as session:
            session.add(Order(amount_cents=-100, status="pending"))


@pytest.mark.asyncio
async def test_duplicate_job_rejected(session_factory):
    """An order cannot have more than one processing job."""
    async with session_factory.begin() as session:
        order, _ = await OrderRepository.create(session, 4000)
        order_id = order.id

    with pytest.raises(IntegrityError):
        async with session_factory.begin() as session:
            session.add(Job(order_id=order_id, status="queued", attempts=0))


@pytest.mark.asyncio
async def test_orphan_job_rejected(session_factory):
    """A job cannot reference a nonexistent order."""
    with pytest.raises(IntegrityError):
        async with session_factory.begin() as session:
            session.add(Job(order_id="nonexistent-order", status="queued", attempts=0))


@pytest.mark.asyncio
async def test_duplicate_idempotency_key_rejected(session_factory):
    """An idempotency key cannot be reused for another order."""
    async with session_factory.begin() as session:
        first, _ = await OrderRepository.create(session, 1000)
        second, _ = await OrderRepository.create(session, 2000)
        first_id = first.id
        second_id = second.id
        session.add(
            Transaction(
                order_id=first_id,
                idempotency_key="shared-key",
                amount_cents=1000,
                status="committed",
            )
        )

    with pytest.raises(IntegrityError):
        async with session_factory.begin() as session:
            session.add(
                Transaction(
                    order_id=second_id,
                    idempotency_key="shared-key",
                    amount_cents=2000,
                    status="committed",
                )
            )
