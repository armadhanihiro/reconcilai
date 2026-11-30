"""Integration tests for deterministic recovery authorization."""

# pylint: disable=redefined-outer-name

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.database.audit import record_event
from app.database.models import AgentRun, Incident, Job, Order, Transaction
from app.database.repositories import OrderRepository, SystemStateRepository
from app.database.session import transaction
from app.scenarios.definitions import ScenarioType
from app.scenarios.simulator import inject_incident
from app.tools.contracts import ToolContext
from app.tools.factory import create_agent_registry

REASON = "Recovery justified by observed database evidence."


async def prepare_incident(scenario=ScenarioType.COMPOUND_INCIDENT):
    incident = await inject_incident(scenario, order_count=10)

    async with transaction() as session:
        record = await session.get(Incident, incident["incident_id"])
        record.status = "investigating"
        run = AgentRun(incident_id=record.id, status="running")

        session.add(run)
        await session.flush()

        context = ToolContext(run_id=run.id, incident_id=record.id)

        rows = (
            await session.execute(
                select(Job, Transaction).outerjoin(
                    Transaction, Transaction.order_id == Job.order_id
                )
            )
        ).all()

        groups = {
            "queued": [],
            "stale": [],
            "lost_ack": [],
        }

        for job, ledger in rows:
            if job.status == "queued":
                groups["queued"].append(job.id)
            elif ledger is None:
                groups["stale"].append(job.id)
            else:
                groups["lost_ack"].append(job.id)

        return context, groups


async def collect_inspection(context, name, arguments=None):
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


async def execute(name, context, job_ids=None):
    registry = create_agent_registry()
    arguments = {"reason": REASON}

    if name == "restart_worker":
        await collect_inspection(context, "inspect_worker")

    if job_ids is not None:
        arguments["job_ids"] = job_ids
        queue = await collect_inspection(context, "inspect_queue", {"limit": 100})

        if name in {"reconcile_jobs", "quarantine_jobs"}:
            for job in queue["jobs"]:
                if job["job_id"] in job_ids:
                    await collect_inspection(
                        context, "inspect_transaction", {"order_id": job["order_id"]}
                    )

    return await registry.execute(name, arguments, context)


def test_complete_registry():
    registry = create_agent_registry()
    assert len(registry.list_tools()) == 12


@pytest.mark.asyncio
async def test_restart_worker(isolated_database):
    context, _ = await prepare_incident()
    result = await execute("restart_worker", context)

    assert result.success is True
    assert result.data["worker_enabled"] is True

    async with isolated_database() as session:
        enabled = await SystemStateRepository.get(session, "worker_enabled")
        assert enabled == "true"


@pytest.mark.asyncio
async def test_release_stale_jobs(isolated_database):
    context, groups = await prepare_incident()
    result = await execute("release_stale_jobs", context, groups["stale"])

    assert result.success is True
    assert result.data["affected_jobs"] == 3

    async with isolated_database() as session:
        for job_id in groups["stale"]:
            job = await session.get(Job, job_id)
            assert job.status == "queued"
            assert job.lease_token is None
            assert job.lease_expires_at is None


@pytest.mark.asyncio
async def test_reconcile_preserves_ledger(isolated_database):
    context, groups = await prepare_incident()

    async with isolated_database() as session:
        before = list((await session.scalars(select(Transaction))).all())

    result = await execute("reconcile_jobs", context, groups["lost_ack"])
    assert result.success is True
    assert result.data["affected_jobs"] == 3

    async with isolated_database() as session:
        after = list((await session.scalars(select(Transaction))).all())
        assert {(entry.id, entry.amount_cents) for entry in before} == {
            (entry.id, entry.amount_cents) for entry in after
        }

        for job_id in groups["lost_ack"]:
            job = await session.get(Job, job_id)
            order = await session.get(Order, job.order_id)

            assert job.status == "completed"
            assert order.status == "completed"


@pytest.mark.asyncio
async def test_release_committed_job_rejected(isolated_database):
    context, groups = await prepare_incident()
    result = await execute("release_stale_jobs", context, groups["lost_ack"])

    assert result.success is False
    assert result.error_code == "LEDGER_ALREADY_EXISTS"


@pytest.mark.asyncio
async def test_reconcile_without_ledger_rejected(isolated_database):
    context, groups = await prepare_incident()
    result = await execute("reconcile_jobs", context, groups["stale"])

    assert result.success is False
    assert result.error_code == "MISSING_LEDGER"


@pytest.mark.asyncio
async def test_active_lease_rejected(isolated_database):
    context, groups = await prepare_incident()
    job_id = groups["stale"][0]

    async with transaction() as session:
        job = await session.get(Job, job_id)
        job.lease_expires_at = (
            datetime.now(timezone.utc) + timedelta(minutes=5)
        ).isoformat()

    result = await execute("release_stale_jobs", context, [job_id])
    assert result.success is False
    assert result.error_code == "LEASE_NOT_EXPIRED"


@pytest.mark.asyncio
async def test_batch_rollback(isolated_database):
    context, groups = await prepare_incident()
    stale_id = groups["stale"][0]
    committed_id = groups["lost_ack"][0]
    result = await execute("release_stale_jobs", context, [stale_id, committed_id])

    assert result.success is False

    async with isolated_database() as session:
        job = await session.get(Job, stale_id)
        run = await session.get(AgentRun, context.run_id)

        assert job.status == "processing"
        assert job.lease_token is not None
        assert run.recovery_count == 0


@pytest.mark.asyncio
async def test_outside_scope_rejected(isolated_database):
    context, _ = await prepare_incident()

    async with transaction() as session:
        _, job = await OrderRepository.create(session, 5000)
        job_id = job.id

    result = await execute("retry_jobs", context, [job_id])

    assert result.success is False
    assert result.error_code == "OUTSIDE_INCIDENT_SCOPE"


@pytest.mark.asyncio
async def test_recovery_kill_switch(isolated_database):
    context, _ = await prepare_incident()

    async with transaction() as session:
        await SystemStateRepository.set(session, "kill_switch", "true")

    result = await execute("restart_worker", context)
    assert result.success is False
    assert result.error_code == "KILL_SWITCH_ACTIVE"


@pytest.mark.asyncio
async def test_recovery_budget(isolated_database):
    context, _ = await prepare_incident()

    async with transaction() as session:
        run = await session.get(AgentRun, context.run_id)
        run.recovery_count = 5

    result = await execute("restart_worker", context)
    assert result.success is False
    assert result.error_code == "RECOVERY_BUDGET_EXHAUSTED"


@pytest.mark.asyncio
async def test_inactive_run_rejected(isolated_database):
    context, _ = await prepare_incident()

    async with transaction() as session:
        run = await session.get(AgentRun, context.run_id)
        run.status = "stopped"

    result = await execute("restart_worker", context)
    assert result.success is False
    assert result.error_code == "RUN_NOT_ACTIVE"


@pytest.mark.asyncio
async def test_expired_run_rejected(isolated_database):
    context, _ = await prepare_incident()

    async with transaction() as session:
        run = await session.get(AgentRun, context.run_id)
        run.started_at = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()

    result = await execute("restart_worker", context)
    assert result.success is False
    assert result.error_code == "RUN_TIMEOUT"


@pytest.mark.asyncio
async def test_retry_failed_job(isolated_database):
    context, groups = await prepare_incident()
    job_id = groups["stale"][0]

    async with transaction() as session:
        job = await session.get(Job, job_id)
        job.status = "failed"

    result = await execute("retry_jobs", context, [job_id])
    assert result.success is True

    async with isolated_database() as session:
        job = await session.get(Job, job_id)
        assert job.status == "queued"


@pytest.mark.asyncio
async def test_retry_limit(isolated_database):
    context, groups = await prepare_incident()
    job_id = groups["stale"][0]

    async with transaction() as session:
        job = await session.get(Job, job_id)
        job.status = "failed"
        job.attempts = 3

    result = await execute("retry_jobs", context, [job_id])
    assert result.success is False
    assert result.error_code == "RETRY_LIMIT_REACHED"


@pytest.mark.asyncio
async def test_unnecessary_quarantine_rejected(isolated_database):
    context, groups = await prepare_incident()
    result = await execute("quarantine_jobs", context, groups["lost_ack"])

    assert result.success is False
    assert result.error_code == "NO_INTEGRITY_CONFLICT"


@pytest.mark.asyncio
async def test_duplicate_job_ids_rejected(isolated_database):
    context, groups = await prepare_incident()
    job_id = groups["stale"][0]
    result = await execute("release_stale_jobs", context, [job_id, job_id])

    assert result.success is False
    assert result.error_code == "INVALID_ARGUMENTS"


@pytest.mark.asyncio
async def test_quarantine_integrity_conflict(isolated_database):
    context, groups = await prepare_incident()
    job_id = groups["stale"][0]

    async with transaction() as session:
        job = await session.get(Job, job_id)
        order = await session.get(Order, job.order_id)

        session.add(
            Transaction(
                order_id=order.id,
                idempotency_key=f"order:{order.id}",
                amount_cents=order.amount_cents + 100,
                status="committed",
            )
        )

    result = await execute("quarantine_jobs", context, [job_id])
    assert result.success is True

    async with isolated_database() as session:
        job = await session.get(Job, job_id)
        order = await session.get(Order, job.order_id)

        assert job.status == "quarantined"
        assert order.status == "quarantined"
