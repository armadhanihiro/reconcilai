"""Atomic job claiming and lease ownership management."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database.audit import append_event
from app.database.models import Job, Order, utc_now
from app.database.repositories import SystemStateRepository
from app.database.session import transaction
from app.safety.policy import MAX_JOB_ATTEMPTS


@dataclass(frozen=True, slots=True)
class JobLease:
    """Immutable reference to a claimed job."""

    job_id: str
    order_id: str
    lease_token: str
    expires_at: str
    attempt: int


async def processing_allowed(session: AsyncSession) -> bool:
    """Check whether transaction processing is permitted."""
    worker_enabled = await SystemStateRepository.get(session, "worker_enabled", "false")
    kill_switch = await SystemStateRepository.get(session, "kill_switch", "true")

    return worker_enabled == "true" and kill_switch == "false"


async def claim_next_job() -> JobLease | None:
    """Atomically claim the oldest eligible queued job."""
    async with transaction() as session:
        if not await processing_allowed(session):
            return None

        statement = (
            select(Job)
            .join(Order, Order.id == Job.order_id)
            .where(
                Job.status == "queued",
                Order.status == "pending",
                Job.attempts < MAX_JOB_ATTEMPTS,
            )
            .order_by(Job.created_at, Job.id)
            .limit(1)
        )
        job = await session.scalar(statement)

        if job is None:
            return None

        now = datetime.now(timezone.utc)
        expires_at = (now + timedelta(seconds=settings.job_lease_seconds)).isoformat(
            timespec="microseconds"
        )
        token = str(uuid4())

        job.status = "processing"
        job.lease_token = token
        job.lease_expires_at = expires_at
        job.attempts += 1
        job.updated_at = utc_now()
        job.last_error = None

        await append_event(
            session,
            "job_claimed",
            {
                "job_id": job.id,
                "order_id": job.order_id,
                "lease_token": token,
                "lease_expires_at": expires_at,
                "attempt": job.attempts,
            },
        )

        return JobLease(
            job_id=job.id,
            order_id=job.order_id,
            lease_token=token,
            expires_at=expires_at,
            attempt=job.attempts,
        )


async def get_owned_job(session: AsyncSession, lease: JobLease) -> Job | None:
    """Validate current ownership before any job mutation."""
    job = await session.get(Job, lease.job_id)

    if job is None:
        return None

    if (
        job.order_id != lease.order_id
        or job.status != "processing"
        or job.lease_token != lease.lease_token
        or job.lease_expires_at is None
    ):
        return None

    expires_at = datetime.fromisoformat(job.lease_expires_at)

    if expires_at <= datetime.now(timezone.utc):
        return None

    return job
