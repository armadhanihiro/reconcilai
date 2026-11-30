"""Defense-in-depth tests for deterministic safety boundaries."""

import pytest

from app.config import settings
from app.database.models import AgentRun, Incident, Job
from app.database.repositories import OrderRepository
from app.database.session import transaction
from app.environment.queue import claim_next_job
from app.safety.policy import MAX_JOB_ATTEMPTS, PolicyViolation, authorize_recovery
from app.tools.factory import create_agent_registry
from tests.test_recovery import prepare_incident


def test_production_registry_is_sealed():
    registry = create_agent_registry()
    assert registry.is_sealed is True
    assert len(registry.list_tools()) == 12


def test_sealed_registry_rejects_registration():
    registry = create_agent_registry()
    definition = registry.list_tools()[0]
    with pytest.raises(RuntimeError, match="sealed"):
        registry.register(definition)


@pytest.mark.asyncio
async def test_direct_recovery_step_budget(isolated_database):
    context, _ = await prepare_incident()

    async with transaction() as session:
        run = await session.get(AgentRun, context.run_id)
        run.step_count = settings.agent_max_steps + 1

    async with transaction() as session:
        with pytest.raises(PolicyViolation) as exc:
            await authorize_recovery(session, context, "restart_worker")

        assert exc.value.code == "STEP_BUDGET_EXHAUSTED"


@pytest.mark.asyncio
async def test_last_allowed_tool_step(isolated_database):
    context, _ = await prepare_incident()

    async with transaction() as session:
        run = await session.get(AgentRun, context.run_id)
        run.step_count = settings.agent_max_steps

    async with transaction() as session:
        run = await authorize_recovery(session, context, "restart_worker")
        assert run.id == context.run_id


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "scope",
    [
        None,
        "invalid",
        [],
        [123],
        [""],
        ["duplicate", "duplicate"],
    ],
)
async def test_malformed_incident_scope_rejected(isolated_database, scope):
    context, _ = await prepare_incident()

    async with transaction() as session:
        incident = await session.get(Incident, context.incident_id)
        incident.symptoms = {
            **incident.symptoms,
            "affected_order_ids": scope,
        }

    async with transaction() as session:
        with pytest.raises(PolicyViolation) as exc:
            await authorize_recovery(session, context, "restart_worker")

        assert exc.value.code == "INVALID_INCIDENT_SCOPE"


@pytest.mark.asyncio
async def test_direct_duplicate_batch_rejected(isolated_database):
    context, groups = await prepare_incident()
    job_id = groups["stale"][0]

    async with transaction() as session:
        with pytest.raises(PolicyViolation) as exc:
            await authorize_recovery(
                session, context, "release_stale_jobs", [job_id, job_id]
            )

        assert exc.value.code == "INVALID_RECOVERY_BATCH"


@pytest.mark.asyncio
async def test_direct_empty_batch_rejected(isolated_database):
    context, _ = await prepare_incident()

    async with transaction() as session:
        with pytest.raises(PolicyViolation) as exc:
            await authorize_recovery(session, context, "release_stale_jobs", [])

        assert exc.value.code == "INVALID_RECOVERY_BATCH"


@pytest.mark.asyncio
async def test_worker_cannot_claim_exhausted_job(isolated_database):
    async with transaction() as session:
        _, job = await OrderRepository.create(session, 1000)
        job.attempts = MAX_JOB_ATTEMPTS
        job_id = job.id

    assert await claim_next_job() is None

    async with isolated_database() as session:
        job = await session.get(Job, job_id)
        assert job.status == "queued"
        assert job.attempts == MAX_JOB_ATTEMPTS


@pytest.mark.asyncio
async def test_worker_skips_exhausted_job(isolated_database):
    async with transaction() as session:
        _, exhausted = await OrderRepository.create(session, 1000)
        exhausted.attempts = MAX_JOB_ATTEMPTS
        _, eligible = await OrderRepository.create(session, 2000)
        eligible_id = eligible.id

    lease = await claim_next_job()
    assert lease is not None
    assert lease.job_id == eligible_id
    assert lease.attempt == 1
