"""Database-backed business and transaction metrics."""

from sqlalchemy import case, func, select
from sqlalchemy.sql.functions import count

from app.database.models import Job, Order, Transaction
from app.database.repositories import SystemStateRepository
from app.database.session import ASYNC_SESSION_FACTORY


def count_status(model, status: str):
    return func.coalesce(
        func.sum(case((model.status == status, 1), else_=0)),
        0,
    )


async def get_metrics():
    async with ASYNC_SESSION_FACTORY() as session:
        async with session.begin():
            order_result = await session.execute(
                select(
                    count(Order.id).label("total"),
                    count_status(Order, "completed").label("completed"),
                    count_status(Order, "pending").label("pending"),
                    count_status(Order, "quarantined").label("quarantined"),
                    func.coalesce(func.sum(Order.amount_cents), 0).label(
                        "total_amount_cents"
                    ),
                )
            )

            orders = dict(order_result.mappings().one())

            job_result = await session.execute(
                select(
                    count_status(Job, "queued").label("queued"),
                    count_status(Job, "processing").label("processing"),
                    count_status(Job, "failed").label("failed"),
                    count_status(Job, "completed").label("completed"),
                    count_status(Job, "quarantined").label("quarantined"),
                )
            )

            jobs = dict(job_result.mappings().one())

            ledger_result = await session.execute(
                select(
                    count(Transaction.id).label("committed_transactions"),
                    func.coalesce(func.sum(Transaction.amount_cents), 0).label(
                        "committed_amount_cents"
                    ),
                )
            )

            ledger = dict(ledger_result.mappings().one())
            duplicate_query = (
                select(Transaction.order_id)
                .group_by(Transaction.order_id)
                .having(count(Transaction.id) > 1)
                .subquery()
            )
            duplicates = await session.scalar(
                select(count()).select_from(duplicate_query)
            )
            uncertain = await session.scalar(
                select(count(Order.id))
                .join(Transaction, Transaction.order_id == Order.id)
                .where(Order.status != "completed")
            )

            missing_jobs = await session.scalar(
                select(count(Order.id))
                .outerjoin(Job, Job.order_id == Order.id)
                .where(Job.id.is_(None))
            )

            state = await SystemStateRepository.get_all(session)

    total = orders["total"]
    completed = orders["completed"]

    return {
        "orders": orders,
        "jobs": jobs,
        "ledger": ledger,
        "duplicate_transactions": duplicates or 0,
        "uncertain_transactions": uncertain or 0,
        "missing_jobs": missing_jobs or 0,
        "completion_rate": (round(completed / total * 100, 2) if total else 0.0),
        "worker_enabled": (state.get("worker_enabled") == "true"),
        "kill_switch": (state.get("kill_switch") == "true"),
    }
