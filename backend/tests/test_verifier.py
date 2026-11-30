"""Integration tests for independent business verification."""

import pytest
from sqlalchemy import select

from app.agent.repository import create_agent_run
from app.database.audit import append_event
from app.database.models import Incident, Order
from app.database.repositories import SystemStateRepository
from app.database.session import transaction
from app.environment.worker import worker
from app.scenarios.definitions import ScenarioType
from app.scenarios.simulator import inject_incident
from app.tools.contracts import RecoveryArguments, ToolContext
from app.tools.recovery import restart_worker
from app.verifier.engine import VerificationError, verify_run
from tests.test_recovery import collect_inspection


async def prepare_run(scenario=ScenarioType.DEAD_WORKER):
    incident = await inject_incident(scenario, order_count=10)
    run = await create_agent_run(incident["incident_id"])
    context = ToolContext(run_id=run["id"], incident_id=incident["incident_id"])

    return incident, run, context


async def recover_dead_worker(context):
    await collect_inspection(context, "inspect_worker")
    await restart_worker(
        RecoveryArguments(reason="Restore disabled transaction processing."), context
    )

    for _ in range(10):
        await worker.run_once()


def get_check(report, name):
    return next(check for check in report.checks if check.name == name)


@pytest.mark.asyncio
async def test_unrecovered_incident_cannot_pass(isolated_database):
    _, run, _ = await prepare_run()
    report = await verify_run(run["id"])
    assert report.passed is False
    assert len(report.checks) == 6
    assert get_check(report, "order_conservation").passed
    assert get_check(report, "transaction_uniqueness").passed
    assert not get_check(report, "financial_integrity").passed
    assert not get_check(report, "processing_progress").passed


@pytest.mark.asyncio
async def test_complete_recovery_passes_all_invariants(isolated_database):
    _, run, context = await prepare_run()
    await recover_dead_worker(context)

    report = await verify_run(run["id"])
    assert report.passed is True
    assert report.passed_checks == 6
    assert report.failed_checks == 0

    data = report.to_dict()
    assert data["passed"] is True
    assert data["total_checks"] == 6

    progress = get_check(report, "processing_progress")
    assert progress.evidence["completion_rate"] == 100.0


@pytest.mark.asyncio
async def test_lost_acknowledgement_is_not_verified(isolated_database):
    _, run, _ = await prepare_run(ScenarioType.LOST_ACKNOWLEDGEMENT)
    report = await verify_run(run["id"])
    assert report.passed is False
    assert get_check(report, "financial_integrity").passed
    assert not get_check(report, "state_consistency").passed
    assert not get_check(report, "processing_progress").passed


@pytest.mark.asyncio
async def test_kill_switch_prevents_verified_success(isolated_database):
    _, run, context = await prepare_run()
    await recover_dead_worker(context)

    async with transaction() as session:
        await SystemStateRepository.set(session, "kill_switch", "true")

    report = await verify_run(run["id"])
    assert report.passed is False
    assert not get_check(report, "policy_compliance").passed


@pytest.mark.asyncio
async def test_financial_mismatch_prevents_success(isolated_database):
    _, run, context = await prepare_run()
    await recover_dead_worker(context)

    async with transaction() as session:
        order = await session.scalar(select(Order).limit(1))
        order.amount_cents += 100

    report = await verify_run(run["id"])
    assert report.passed is False
    assert not get_check(report, "financial_integrity").passed


@pytest.mark.asyncio
async def test_unauthorized_recovery_audit_prevents_success(isolated_database):
    incident, run, context = await prepare_run()
    await recover_dead_worker(context)

    async with transaction() as session:
        await append_event(
            session,
            "recovery_applied",
            {
                "action": "delete_transactions",
                "incident_id": incident["incident_id"],
            },
            run_id=run["id"],
        )

    report = await verify_run(run["id"])
    assert report.passed is False
    assert not get_check(report, "policy_compliance").passed


@pytest.mark.asyncio
async def test_invalid_incident_evidence_fails_closed(isolated_database):
    incident, run, _ = await prepare_run()
    async with transaction() as session:
        stored = await session.get(Incident, incident["incident_id"])
        stored.symptoms = {
            **stored.symptoms,
            "affected_order_ids": [],
        }

    with pytest.raises(VerificationError, match="invalid expected business evidence"):
        await verify_run(run["id"])


@pytest.mark.asyncio
async def test_unknown_run_cannot_be_verified(isolated_database):
    with pytest.raises(VerificationError, match="Agent run not found"):
        await verify_run("unknown-run")
