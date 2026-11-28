from sqlalchemy import select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import (
    Job,
    Order,
    SystemState,
    Transaction,
    generate_id,
    utc_now,
)
from app.database.session import transaction

DEFAULT_SYSTEM_STATE = {
    "worker_enabled": "true",
    "kill_switch": "false",
    "fault_mode": "none",
}


def serialize_model(instance) -> dict:
    return {
        column.key: getattr(instance, column.key)
        for column in instance.__table__.columns
    }


class OrderRepository:
    @staticmethod
    async def create(session: AsyncSession, amount_cents: int):
        now = utc_now()
        order = Order(
            id=generate_id(),
            amount_cents=amount_cents,
            status="pending",
            created_at=now,
        )

        session.add(order)
        await session.flush()

        job = Job(
            id=generate_id(),
            order_id=order.id,
            status="queued",
            attempts=0,
            created_at=now,
            updated_at=now,
        )

        session.add(job)
        await session.flush()

        return order, job

    @staticmethod
    def detail_query():
        return (
            select(Order, Job, Transaction)
            .outerjoin(Job, Job.order_id == Order.id)
            .outerjoin(Transaction, Transaction.order_id == Order.id)
        )

    @staticmethod
    def serialize_detail(order, job, ledger):
        return {
            **serialize_model(order),
            "job_id": job.id if job else None,
            "job_status": job.status if job else None,
            "attempts": job.attempts if job else None,
            "lease_expires_at": (job.lease_expires_at if job else None),
            "last_error": job.last_error if job else None,
            "transaction_id": ledger.id if ledger else None,
            "committed_amount": (ledger.amount_cents if ledger else None),
        }

    @classmethod
    async def list_all(cls, session: AsyncSession):
        result = await session.execute(
            cls.detail_query().order_by(Order.created_at.desc())
        )

        return [
            cls.serialize_detail(order, job, ledger)
            for order, job, ledger in result.all()
        ]

    @classmethod
    async def get(cls, session: AsyncSession, order_id: str):
        result = await session.execute(cls.detail_query().where(Order.id == order_id))
        row = result.one_or_none()

        if row is None:
            return None

        return cls.serialize_detail(*row)


class SystemStateRepository:
    @staticmethod
    async def get(session: AsyncSession, key: str, default=None):
        state = await session.get(SystemState, key)
        return state.value if state else default

    @staticmethod
    async def set(session: AsyncSession, key: str, value: str):
        statement = sqlite_insert(SystemState).values(key=key, value=value)
        statement = statement.on_conflict_do_update(
            index_elements=["key"], set_={"value": value}
        )
        await session.execute(statement)

    @staticmethod
    async def get_all(session: AsyncSession):
        result = await session.scalars(select(SystemState))

        return {state.key: state.value for state in result.all()}


async def initialize_system_state():
    async with transaction() as session:
        for key, value in DEFAULT_SYSTEM_STATE.items():
            statement = sqlite_insert(SystemState).values(key=key, value=value)
            statement = statement.on_conflict_do_nothing(index_elements=["key"])
            await session.execute(statement)
