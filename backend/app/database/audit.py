from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import AuditEvent, utc_now
from app.database.repositories import serialize_model
from app.database.session import ASYNC_SESSION_FACTORY, transaction


async def append_event(
    session: AsyncSession, event_type: str, payload: dict, run_id: str | None = None
):
    event = AuditEvent(
        run_id=run_id, event_type=event_type, payload=payload, timestamp=utc_now()
    )
    session.add(event)
    await session.flush()

    return event


async def record_event(event_type: str, payload: dict, run_id: str | None = None):
    async with transaction() as session:
        event = await append_event(session, event_type, payload, run_id)

        return serialize_model(event)


async def get_events(
    run_id: str | None = None, limit: int = 100, after_id: int | None = None
):
    limit = max(1, min(limit, 1000))

    async with ASYNC_SESSION_FACTORY() as session:
        statement = select(AuditEvent)

        if run_id is not None:
            statement = statement.where(AuditEvent.run_id == run_id)

        if after_id is not None:
            statement = statement.where(AuditEvent.id > after_id).order_by(
                AuditEvent.id.asc()
            )
        else:
            statement = statement.order_by(AuditEvent.id.desc())

        result = await session.scalars(statement.limit(limit))
        events = [serialize_model(event) for event in result.all()]
        return events if after_id is not None else list(reversed(events))
