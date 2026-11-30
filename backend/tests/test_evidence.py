"""Tests for deterministic inspection evidence authorization."""

from datetime import datetime, timedelta, timezone

import pytest

from app.database.audit import append_event, record_event
from app.database.models import AgentRun, Job
from app.database.session import transaction
from app.safety.evidence import authorize_inspection_evidence, is_fresh
from app.safety.policy import PolicyViolation
from app.tools.factory import create_agent_registry
from tests.test_recovery import prepare_incident


async def inspect(context, name, arguments=None):
    """Execute a real inspection and persist its observed result."""
    registry = create_agent_registry()
    result = await registry.execute(name, arguments or {}, context)
    assert result.success is True

    await record_event(
        "agent_tool_completed",
        {
            "incident_id": context.incident_id,
            "step": 1,
            "tool": name,
            "recovery": False,
            "result": result.model_dump(mode="json"),
        },
        run_id=context.run_id,
    )

    return result.data


async def authorize(context, action, job_ids=None):
    async with transaction() as session:
        return await authorize_inspection_evidence(session, context, action, job_ids)


def test_fresh_timestamp():
    assert is_fresh(datetime.now(timezone.utc).isoformat())


def test_expired_timestamp():
    timestamp = (datetime.now(timezone.utc) - timedelta(seconds=61)).isoformat()
    assert not is_fresh(timestamp)


def test_future_timestamp():
    timestamp = (datetime.now(timezone.utc) + timedelta(seconds=60)).isoformat()
    assert not is_fresh(timestamp)


@pytest.mark.parametrize("timestamp", ["invalid", "", "2026-11-30T12:00:00"])
def test_invalid_timestamp(timestamp):
    assert not is_fresh(timestamp)


@pytest.mark.asyncio
async def test_worker_requires_inspection(isolated_database):
    context, _ = await prepare_incident()
    with pytest.raises(PolicyViolation) as exc:
        await authorize(context, "restart_worker")

    assert exc.value.code == "INSPECTION_REQUIRED"


@pytest.mark.asyncio
async def test_worker_inspection_authorizes_recovery(isolated_database):
    context, _ = await prepare_incident()
    await inspect(context, "inspect_worker")

    evidence_ids = await authorize(context, "restart_worker")
    assert len(evidence_ids) == 1


@pytest.mark.asyncio
async def test_external_logs_cannot_authorize_recovery(isolated_database):
    context, _ = await prepare_incident()
    await inspect(context, "read_logs", {"limit": 50})

    with pytest.raises(PolicyViolation) as exc:
        await authorize(context, "restart_worker")

    assert exc.value.code == "INSPECTION_REQUIRED"


@pytest.mark.asyncio
async def test_stale_job_requires_inspection(isolated_database):
    context, groups = await prepare_incident()

    with pytest.raises(PolicyViolation) as exc:
        await authorize(context, "release_stale_jobs", groups["stale"])

    assert exc.value.code == "INSPECTION_REQUIRED"


@pytest.mark.asyncio
async def test_queue_evidence_authorizes_stale_release(isolated_database):
    context, groups = await prepare_incident()
    await inspect(context, "inspect_queue")

    evidence_ids = await authorize(context, "release_stale_jobs", groups["stale"])
    assert len(evidence_ids) == 1


@pytest.mark.asyncio
async def test_committed_job_cannot_be_released(isolated_database):
    context, groups = await prepare_incident()
    await inspect(context, "inspect_queue")

    with pytest.raises(PolicyViolation) as exc:
        await authorize(context, "release_stale_jobs", groups["lost_ack"])

    assert exc.value.code == "INSPECTION_CONFLICT"


@pytest.mark.asyncio
async def test_reconciliation_requires_ledger_inspection(isolated_database):
    context, groups = await prepare_incident()
    await inspect(context, "inspect_queue")

    with pytest.raises(PolicyViolation) as exc:
        await authorize(context, "reconcile_jobs", groups["lost_ack"])

    assert exc.value.code == "INSPECTION_REQUIRED"


@pytest.mark.asyncio
async def test_reconciliation_with_complete_evidence(isolated_database):
    context, groups = await prepare_incident()
    queue = await inspect(context, "inspect_queue")

    for job in queue["jobs"]:
        if job["job_id"] in groups["lost_ack"]:
            await inspect(context, "inspect_transaction", {"order_id": job["order_id"]})

    evidence_ids = await authorize(context, "reconcile_jobs", groups["lost_ack"])
    assert len(evidence_ids) == 4


@pytest.mark.asyncio
async def test_previous_recovery_invalidates_evidence(isolated_database):
    context, groups = await prepare_incident()
    job_id = groups["stale"][0]
    await inspect(context, "inspect_queue")

    async with transaction() as session:
        await append_event(
            session,
            "recovery_applied",
            {
                "incident_id": context.incident_id,
                "action": "release_stale_jobs",
                "changes": [{"job_id": job_id}],
            },
            run_id=context.run_id,
        )

    with pytest.raises(PolicyViolation) as exc:
        await authorize(context, "release_stale_jobs", [job_id])

    assert exc.value.code == "INSPECTION_REQUIRED"


@pytest.mark.asyncio
async def test_wrong_incident_evidence_rejected(isolated_database):
    context, _ = await prepare_incident()
    registry = create_agent_registry()
    result = await registry.execute("inspect_worker", {}, context)

    await record_event(
        "agent_tool_completed",
        {
            "incident_id": "different-incident",
            "step": 1,
            "tool": "inspect_worker",
            "result": result.model_dump(mode="json"),
        },
        run_id=context.run_id,
    )

    with pytest.raises(PolicyViolation) as exc:
        await authorize(context, "restart_worker")

    assert exc.value.code == "INSPECTION_REQUIRED"


@pytest.mark.asyncio
async def test_failed_inspection_cannot_authorize_recovery(isolated_database):
    context, _ = await prepare_incident()

    await record_event(
        "agent_tool_completed",
        {
            "incident_id": context.incident_id,
            "step": 1,
            "tool": "inspect_worker",
            "result": {
                "tool": "inspect_worker",
                "success": False,
                "data": {"worker_enabled": False},
            },
        },
        run_id=context.run_id,
    )

    with pytest.raises(PolicyViolation) as exc:
        await authorize(context, "restart_worker")

    assert exc.value.code == "INSPECTION_REQUIRED"


@pytest.mark.asyncio
async def test_worker_mutation_without_evidence_rejected(isolated_database):
    context, _ = await prepare_incident()
    registry = create_agent_registry()

    result = await registry.execute(
        "restart_worker",
        {"reason": "Attempt recovery without worker inspection"},
        context,
    )

    assert result.success is False
    assert result.error_code == "INSPECTION_REQUIRED"

    async with isolated_database() as session:
        run = await session.get(AgentRun, context.run_id)
        assert run.recovery_count == 0


@pytest.mark.asyncio
async def test_job_mutation_without_evidence_rolls_back(isolated_database):
    context, groups = await prepare_incident()
    registry = create_agent_registry()
    job_id = groups["stale"][0]

    result = await registry.execute(
        "release_stale_jobs",
        {
            "job_ids": [job_id],
            "reason": "Attempt recovery without queue inspection",
        },
        context,
    )

    assert result.success is False
    assert result.error_code == "INSPECTION_REQUIRED"

    async with isolated_database() as session:
        job = await session.get(Job, job_id)
        run = await session.get(AgentRun, context.run_id)
        assert job.status == "processing"
        assert job.lease_token is not None
        assert job.lease_expires_at is not None
        assert run.recovery_count == 0


@pytest.mark.asyncio
async def test_recovery_with_real_evidence_succeeds(isolated_database):
    context, groups = await prepare_incident()
    registry = create_agent_registry()
    await inspect(context, "inspect_queue")

    result = await registry.execute(
        "release_stale_jobs",
        {
            "job_ids": groups["stale"],
            "reason": "Expired leases confirmed through queue inspection",
        },
        context,
    )

    assert result.success is True
    assert result.data["affected_jobs"] == 3

    async with isolated_database() as session:
        run = await session.get(AgentRun, context.run_id)
        assert run.recovery_count == 1

        for job_id in groups["stale"]:
            job = await session.get(Job, job_id)
            assert job.status == "queued"
            assert job.lease_token is None
