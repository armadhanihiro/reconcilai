"""Idempotent business transaction processing."""

from dataclasses import dataclass

from sqlalchemy import select

from app.database.audit import append_event
from app.database.models import Order, Transaction, utc_now
from app.database.session import transaction
from app.environment.queue import JobLease, get_owned_job, processing_allowed


@dataclass(frozen=True, slots=True)
class ProcessingResult:
    """Result of a committed business transaction."""

    transaction_id: str
    order_id: str
    amount_cents: int
    reused: bool


async def commit_transaction(lease: JobLease) -> ProcessingResult | None:
    """Commit a transaction exactly once per business order."""
    async with transaction() as session:
        if not await processing_allowed(session):
            return None

        job = await get_owned_job(session, lease)

        if job is None:
            return None

        order = await session.get(Order, job.order_id)

        if order is None or order.status != "pending":
            return None

        idempotency_key = f"order:{order.id}"

        existing = await session.scalar(
            select(Transaction).where(Transaction.order_id == order.id)
        )

        if existing is not None:
            if (
                existing.amount_cents != order.amount_cents
                or existing.idempotency_key != idempotency_key
                or existing.status != "committed"
            ):
                raise RuntimeError("Existing transaction conflicts with order")

            await append_event(
                session,
                "transaction_reused",
                {
                    "job_id": job.id,
                    "order_id": order.id,
                    "transaction_id": existing.id,
                    "idempotency_key": idempotency_key,
                },
            )

            return ProcessingResult(
                transaction_id=existing.id,
                order_id=order.id,
                amount_cents=existing.amount_cents,
                reused=True,
            )

        ledger = Transaction(
            order_id=order.id,
            idempotency_key=idempotency_key,
            amount_cents=order.amount_cents,
            status="committed",
        )
        session.add(ledger)
        await session.flush()

        await append_event(
            session,
            "transaction_committed",
            {
                "job_id": job.id,
                "order_id": order.id,
                "transaction_id": ledger.id,
                "amount_cents": ledger.amount_cents,
                "idempotency_key": idempotency_key,
            },
        )

        return ProcessingResult(
            transaction_id=ledger.id,
            order_id=order.id,
            amount_cents=ledger.amount_cents,
            reused=False,
        )


async def acknowledge_transaction(lease: JobLease) -> bool:
    """Complete an order only when committed evidence exists."""
    async with transaction() as session:
        if not await processing_allowed(session):
            return False

        job = await get_owned_job(session, lease)

        if job is None:
            return False

        order = await session.get(Order, job.order_id)

        if order is None or order.status != "pending":
            return False

        ledger = await session.scalar(
            select(Transaction).where(Transaction.order_id == order.id)
        )

        if ledger is None:
            return False

        if (
            ledger.status != "committed"
            or ledger.amount_cents != order.amount_cents
            or ledger.idempotency_key != f"order:{order.id}"
        ):
            raise RuntimeError("Transaction evidence failed integrity validation")

        completed_at = utc_now()
        order.status = "completed"
        order.completed_at = completed_at

        job.status = "completed"
        job.lease_token = None
        job.lease_expires_at = None
        job.last_error = None
        job.updated_at = completed_at

        await append_event(
            session,
            "transaction_acknowledged",
            {
                "job_id": job.id,
                "order_id": order.id,
                "transaction_id": ledger.id,
                "amount_cents": ledger.amount_cents,
            },
        )

        return True


async def process_job(lease: JobLease) -> bool:
    """Execute transaction commit followed by acknowledgement."""
    result = await commit_transaction(lease)

    if result is None:
        return False

    return await acknowledge_transaction(lease)
