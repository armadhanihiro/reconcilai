"""Integration tests for persistent agent run lifecycle."""

import asyncio

import pytest
from sqlalchemy import select

from app.agent.repository import (
    AgentRunConflictError,
    IncidentNotFoundError,
    create_agent_run,
    finalize_agent_run,
    get_active_agent_run,
    get_agent_run,
    list_agent_runs,
    update_run_progress,
)
from app.agent.runtime import ExecutionOutcome, ExecutionStats, TerminationReason
from app.database.models import AuditEvent, Incident
from app.database.repositories import SystemStateRepository
from app.database.session import transaction
from app.scenarios.definitions import ScenarioType
from app.scenarios.simulator import inject_incident


async def prepare_incident():
    result = await inject_incident(ScenarioType.COMPOUND_INCIDENT, order_count=10)
    return result["incident_id"]


def make_outcome(reason: TerminationReason, tool_calls: int = 0) -> ExecutionOutcome:
    return ExecutionOutcome(
        reason=reason,
        message="Test execution outcome",
        stats=ExecutionStats(tool_calls=tool_calls),
        elapsed_seconds=1.0,
    )


@pytest.mark.asyncio
async def test_create_run_claims_incident(isolated_database):
    incident_id = await prepare_incident()
    run = await create_agent_run(incident_id)
    assert run["status"] == "running"
    assert run["incident_id"] == incident_id
    assert run["step_count"] == 0
    assert run["recovery_count"] == 0

    async with isolated_database() as session:
        incident = await session.get(Incident, incident_id)
        assert incident.status == "investigating"


@pytest.mark.asyncio
async def test_run_creation_is_persisted(isolated_database):
    incident_id = await prepare_incident()
    created = await create_agent_run(incident_id)
    retrieved = await get_agent_run(created["id"])
    assert retrieved == created


@pytest.mark.asyncio
async def test_missing_incident_is_rejected(isolated_database):
    with pytest.raises(IncidentNotFoundError):
        await create_agent_run("missing-incident")


@pytest.mark.asyncio
async def test_duplicate_run_is_rejected(isolated_database):
    incident_id = await prepare_incident()
    await create_agent_run(incident_id)
    with pytest.raises(AgentRunConflictError):
        await create_agent_run(incident_id)


@pytest.mark.asyncio
async def test_concurrent_claim_has_one_winner(isolated_database):
    incident_id = await prepare_incident()
    results = await asyncio.gather(
        *[create_agent_run(incident_id) for _ in range(10)],
        return_exceptions=True,
    )

    successful = [result for result in results if isinstance(result, dict)]
    rejected = [
        result for result in results if isinstance(result, AgentRunConflictError)
    ]
    assert len(successful) == 1
    assert len(rejected) == 9

    runs = await list_agent_runs()
    assert len(runs) == 1


@pytest.mark.asyncio
async def test_kill_switch_blocks_run_creation(isolated_database):
    incident_id = await prepare_incident()
    async with transaction() as session:
        await SystemStateRepository.set(session, "kill_switch", "true")

    with pytest.raises(AgentRunConflictError):
        await create_agent_run(incident_id)

    assert await get_active_agent_run() is None


@pytest.mark.asyncio
async def test_active_run_lookup(isolated_database):
    incident_id = await prepare_incident()
    run = await create_agent_run(incident_id)
    active = await get_active_agent_run()
    assert active["id"] == run["id"]


@pytest.mark.asyncio
async def test_run_listing_by_incident(isolated_database):
    incident_id = await prepare_incident()
    run = await create_agent_run(incident_id)
    runs = await list_agent_runs(incident_id=incident_id)
    assert len(runs) == 1
    assert runs[0]["id"] == run["id"]

    unrelated = await list_agent_runs(incident_id="unrelated-incident")
    assert unrelated == []


@pytest.mark.asyncio
async def test_progress_is_persisted(isolated_database):
    incident_id = await prepare_incident()
    run = await create_agent_run(incident_id)
    updated = await update_run_progress(run["id"], step_count=5)
    assert updated["step_count"] == 5

    retrieved = await get_agent_run(run["id"])
    assert retrieved["step_count"] == 5


@pytest.mark.asyncio
async def test_progress_cannot_move_backwards(isolated_database):
    incident_id = await prepare_incident()
    run = await create_agent_run(incident_id)
    await update_run_progress(run["id"], step_count=5)

    with pytest.raises(AgentRunConflictError):
        await update_run_progress(run["id"], step_count=3)


@pytest.mark.parametrize(
    ("reason", "expected_run", "expected_incident"),
    [
        (
            TerminationReason.CANCELLED,
            "stopped",
            "aborted",
        ),
        (
            TerminationReason.KILL_SWITCH,
            "stopped",
            "aborted",
        ),
        (
            TerminationReason.TIMEOUT,
            "timed_out",
            "escalated",
        ),
        (
            TerminationReason.PROVIDER_ERROR,
            "failed",
            "escalated",
        ),
        (
            TerminationReason.VERIFICATION_REQUIRED,
            "escalated",
            "escalated",
        ),
        (
            TerminationReason.STEP_BUDGET_EXHAUSTED,
            "escalated",
            "escalated",
        ),
    ],
)
@pytest.mark.asyncio
async def test_safe_terminal_transitions(
    isolated_database, reason, expected_run, expected_incident
):
    incident_id = await prepare_incident()
    run = await create_agent_run(incident_id)
    finalized = await finalize_agent_run(run["id"], make_outcome(reason, tool_calls=4))
    assert finalized["status"] == expected_run
    assert finalized["step_count"] == 4
    assert finalized["finished_at"] is not None
    assert await get_active_agent_run() is None

    async with isolated_database() as session:
        incident = await session.get(Incident, incident_id)
        assert incident.status == expected_incident
        assert incident.resolved_at is None


@pytest.mark.asyncio
async def test_unverified_success_is_rejected(isolated_database):
    incident_id = await prepare_incident()
    run = await create_agent_run(incident_id)
    with pytest.raises(AgentRunConflictError):
        await finalize_agent_run(
            run["id"], make_outcome(TerminationReason.VERIFIED_SUCCESS)
        )

    retrieved = await get_agent_run(run["id"])
    assert retrieved["status"] == "running"


@pytest.mark.asyncio
async def test_double_finalization_is_rejected(isolated_database):
    incident_id = await prepare_incident()
    run = await create_agent_run(incident_id)
    outcome = make_outcome(TerminationReason.CANCELLED)
    await finalize_agent_run(run["id"], outcome)

    with pytest.raises(AgentRunConflictError):
        await finalize_agent_run(run["id"], outcome)


@pytest.mark.asyncio
async def test_terminal_run_progress_is_rejected(isolated_database):
    incident_id = await prepare_incident()
    run = await create_agent_run(incident_id)
    await finalize_agent_run(run["id"], make_outcome(TerminationReason.CANCELLED))

    with pytest.raises(AgentRunConflictError):
        await update_run_progress(run["id"], step_count=10)


@pytest.mark.asyncio
async def test_lifecycle_audit_is_persisted(isolated_database):
    incident_id = await prepare_incident()
    run = await create_agent_run(incident_id)
    await finalize_agent_run(run["id"], make_outcome(TerminationReason.PROVIDER_ERROR))

    async with isolated_database() as session:
        events = await session.scalars(
            select(AuditEvent)
            .where(AuditEvent.run_id == run["id"])
            .order_by(AuditEvent.id)
        )
        events = events.all()

        assert [event.event_type for event in events] == [
            "agent_run_created",
            "agent_run_finalized",
        ]
        assert events[-1].payload["verified_success"] is False
