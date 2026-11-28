from app.database.audit import append_event
from app.database.repositories import OrderRepository
from app.database.session import ASYNC_SESSION_FACTORY, transaction

MAX_ORDER_AMOUNT_CENTS = 1_000_000


async def create_order(amount_cents: int):
    """Create an order, its job, and audit event atomically."""
    if (
        not isinstance(amount_cents, int)
        or isinstance(amount_cents, bool)
        or amount_cents <= 0
        or amount_cents > MAX_ORDER_AMOUNT_CENTS
    ):
        raise ValueError("Invalid order amount")

    async with transaction() as session:
        order, job = await OrderRepository.create(session, amount_cents)

        result = {
            "order_id": order.id,
            "job_id": job.id,
            "amount_cents": order.amount_cents,
            "status": order.status,
        }

        await append_event(session, "order_created", result)
        return result


async def get_orders():
    async with ASYNC_SESSION_FACTORY() as session:
        return await OrderRepository.list_all(session)


async def get_order(order_id: str):
    async with ASYNC_SESSION_FACTORY() as session:
        return await OrderRepository.get(session, order_id)
