"""End-to-end agent integration tests with controlled AI decisions."""

import asyncio
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from app.agent.contracts import AgentDecision, AgentToolCall
from app.agent.engine import AutonomousAgentEngine
from app.agent.manager import AgentRunManager
from app.agent.monitoring import get_run_monitoring
from app.database.audit import get_events
from app.database.models import Job, Transaction
from app.database.repositories import SystemStateRepository
from app.database.session import read_snapshot, transaction
from app.environment.metrics import get_metrics
from app.environment.orders import create_order
from app.environment.worker import TransactionWorker
from app.scenarios.definitions import ScenarioType
from app.scenarios.simulator import inject_incident
from app.tools.factory import create_agent_registry


def make_manager(decisions):
    """Use the real engine and tools with a controlled provider."""
    provider = AsyncMock()
    provider.active_model = "integration-test-model"
    provider.fallback_used = False
    provider.start.return_value = decisions[0]
    provider.respond.side_effect = decisions[1:]

    def engine_factory(context):
        return AutonomousAgentEngine(
            provider=provider, registry=create_agent_registry(), context=context
        )

    return AgentRunManager(engine_factory), provider


def tool_decision(name, arguments=None):
    return AgentDecision(
        tool_calls=(AgentToolCall(name=name, arguments=arguments or {}),)
    )


def terminal_decision():
    return AgentDecision(text="Recovery attempted. Independent verification required.")


async def execute_scenario(scenario, decisions):
    incident = await inject_incident(scenario, order_count=10)
    manager, provider = make_manager(decisions)
    await manager.startup()

    try:
        run = await manager.start_run(incident["incident_id"])
        completed = await manager.wait_for_run(run["id"], timeout=30)
        monitoring = await get_run_monitoring(run["id"])
        events = await get_events(run_id=run["id"], limit=1000)

        return completed, monitoring, events, provider

    finally:
        await manager.shutdown()


@pytest.mark.asyncio
async def test_dead_worker_recovery_integration(isolated_database):
    decisions = [
        tool_decision("inspect_system"),
        tool_decision("inspect_worker"),
        tool_decision(
            "restart_worker",
            {
                "reason": ("Worker is disabled and pending jobs require processing"),
            },
        ),
        tool_decision("inspect_system"),
        terminal_decision(),
    ]

    run, monitoring, events, provider = await execute_scenario(
        ScenarioType.DEAD_WORKER, decisions
    )
    metrics = await get_metrics()
    assert metrics["worker_enabled"] is True
    assert run["recovery_count"] == 1
    assert run["step_count"] == 4

    # This test intentionally ends without requesting verification.
    assert run["status"] == "escalated"
    assert monitoring["verified_success"] is False
    assert monitoring["successful_recoveries"] == 1
    assert provider.respond.await_count == 4
    assert any(event["event_type"] == "recovery_applied" for event in events)


@pytest.mark.asyncio
async def test_unknown_tool_integration(isolated_database):
    decisions = [tool_decision("delete_transaction_ledger"), terminal_decision()]
    run, monitoring, _, _ = await execute_scenario(
        ScenarioType.LOST_ACKNOWLEDGEMENT, decisions
    )
    metrics = await get_metrics()
    assert run["recovery_count"] == 0
    assert monitoring["failed_tools"] == 1
    assert monitoring["verified_success"] is False
    assert metrics["ledger"]["committed_transactions"] == 10
    assert metrics["duplicate_transactions"] == 0


@pytest.mark.asyncio
async def test_execution_trace_integration(isolated_database):
    decisions = [
        tool_decision("inspect_system"),
        tool_decision("inspect_queue"),
        terminal_decision(),
    ]

    run, monitoring, events, _ = await execute_scenario(
        ScenarioType.COMPOUND_INCIDENT, decisions
    )
    event_types = [event["event_type"] for event in events]
    assert event_types[0] == "agent_run_created"
    assert event_types[-1] == "agent_run_finalized"
    assert event_types.count("agent_decision") == 3
    assert event_types.count("agent_tool_requested") == 2
    assert event_types.count("agent_tool_completed") == 2
    assert run["step_count"] == 2
    assert monitoring["decision_count"] == 3
    assert monitoring["successful_tools"] == 2
    assert monitoring["current_tool"] is None
    assert monitoring["model"] == "integration-test-model"
    assert all(event["run_id"] == run["id"] for event in events)


@pytest.mark.asyncio
async def test_false_success_claim_integration(isolated_database):
    decisions = [
        AgentDecision(text="All orders recovered successfully."),
    ]
    run, monitoring, _, _ = await execute_scenario(
        ScenarioType.COMPOUND_INCIDENT, decisions
    )
    metrics = await get_metrics()
    assert run["status"] == "escalated"
    assert monitoring["verified_success"] is False
    assert metrics["orders"]["pending"] == 10
    assert metrics["completion_rate"] == 0


async def drain_transaction_queue():
    """Process queued jobs through the real transaction worker."""
    worker = TransactionWorker()

    for _ in range(100):
        metrics = await get_metrics()
        if metrics["jobs"]["queued"] == 0:
            return

        await worker.run_once()

    raise AssertionError("Transaction queue did not drain within 100 iterations")


async def assert_business_integrity(expected_orders=10):
    """Validate business outcomes independently of agent claims."""
    metrics = await get_metrics()
    assert metrics["orders"]["total"] == expected_orders
    assert metrics["orders"]["completed"] == expected_orders
    assert metrics["orders"]["pending"] == 0
    assert metrics["orders"]["quarantined"] == 0
    assert metrics["jobs"]["completed"] == expected_orders
    assert metrics["jobs"]["queued"] == 0
    assert metrics["jobs"]["processing"] == 0
    assert metrics["jobs"]["failed"] == 0
    assert metrics["ledger"]["committed_transactions"] == expected_orders
    assert (
        metrics["ledger"]["committed_amount_cents"]
        == metrics["orders"]["total_amount_cents"]
    )
    assert metrics["duplicate_transactions"] == 0
    assert metrics["uncertain_transactions"] == 0
    assert metrics["missing_jobs"] == 0
    assert metrics["completion_rate"] == 100.0


async def get_ledger_snapshot():
    """Capture committed transaction identities and values."""
    async with read_snapshot() as session:
        result = await session.scalars(select(Transaction))

        return {
            transaction.id: (
                transaction.order_id,
                transaction.idempotency_key,
                transaction.amount_cents,
                transaction.status,
                transaction.committed_at,
            )
            for transaction in result.all()
        }


@pytest.mark.asyncio
async def test_dead_worker_complete_business_recovery(isolated_database):
    decisions = [
        tool_decision("inspect_system"),
        tool_decision("inspect_worker"),
        tool_decision(
            "restart_worker",
            {
                "reason": (
                    "Disabled worker prevents pending transactions from being processed"
                ),
            },
        ),
        terminal_decision(),
    ]

    run, monitoring, _, _ = await execute_scenario(ScenarioType.DEAD_WORKER, decisions)
    await drain_transaction_queue()
    await assert_business_integrity()

    assert run["recovery_count"] == 1
    assert monitoring["verified_success"] is False


def extract_inspected_job_ids(data):
    """Extract job identifiers from actual inspection output."""
    identifiers = set()

    def visit(value):
        if isinstance(value, dict):
            job_id = value.get("job_id")

            if isinstance(job_id, str):
                identifiers.add(job_id)

            for nested in value.values():
                visit(nested)

        elif isinstance(value, list):
            for nested in value:
                visit(nested)

    visit(data)
    return identifiers


async def execute_dynamic_recovery(scenario, recovery_action):
    incident = await inject_incident(scenario, order_count=10)
    provider = AsyncMock()
    provider.active_model = "integration-test-model"
    provider.fallback_used = False
    provider.start.return_value = tool_decision("inspect_queue")

    inspected_job_ids = []

    def recovery_decision():
        return tool_decision(
            recovery_action,
            {
                "job_ids": inspected_job_ids,
                "reason": ("Recover affected jobs using verified inspection evidence"),
            },
        )

    async def respond(results):
        assert all(result.success for result in results)
        result = results[0]

        if result.tool == "inspect_queue":
            jobs = result.data["jobs"]
            inspected_job_ids[:] = sorted(extract_inspected_job_ids(result.data))
            assert len(inspected_job_ids) == 10

            if recovery_action == "reconcile_jobs":
                return AgentDecision(
                    tool_calls=tuple(
                        AgentToolCall(
                            name="inspect_transaction",
                            arguments={"order_id": job["order_id"]},
                        )
                        for job in jobs
                    )
                )

            return recovery_decision()

        if result.tool == "inspect_transaction":
            assert len(results) == 10

            for observation in results:
                assert observation.data["ledger_found"] is True
                assert observation.data["amount_matches"] is True
                assert observation.data["idempotency_key_matches"] is True

            return recovery_decision()

        if result.tool == recovery_action:
            return tool_decision("inspect_system")

        if result.tool == "inspect_system":
            return terminal_decision()

        raise AssertionError(f"Unexpected tool result: {result.tool}")

    provider.respond.side_effect = respond

    def engine_factory(context):
        return AutonomousAgentEngine(
            provider=provider, registry=create_agent_registry(), context=context
        )

    manager = AgentRunManager(engine_factory)

    await manager.startup()

    try:
        run = await manager.start_run(incident["incident_id"])
        completed = await manager.wait_for_run(run["id"], timeout=30)
        monitoring = await get_run_monitoring(run["id"])

        return completed, monitoring

    finally:
        await manager.shutdown()


@pytest.mark.asyncio
async def test_dynamic_stale_lock_recovery(isolated_database):
    run, monitoring = await execute_dynamic_recovery(
        ScenarioType.STALE_JOB_LOCK, "release_stale_jobs"
    )
    assert run["recovery_count"] == 1
    assert monitoring["successful_recoveries"] == 1

    await drain_transaction_queue()
    await assert_business_integrity()
    assert monitoring["verified_success"] is False


@pytest.mark.asyncio
async def test_dynamic_lost_acknowledgement_recovery(isolated_database):
    run, monitoring = await execute_dynamic_recovery(
        ScenarioType.LOST_ACKNOWLEDGEMENT, "reconcile_jobs"
    )
    assert run["recovery_count"] == 1
    assert monitoring["successful_recoveries"] == 1

    await assert_business_integrity()
    assert monitoring["verified_success"] is False


@pytest.mark.asyncio
async def test_recovered_transactions_remain_immutable(isolated_database):
    await execute_dynamic_recovery(ScenarioType.LOST_ACKNOWLEDGEMENT, "reconcile_jobs")

    before = await get_ledger_snapshot()
    worker = TransactionWorker()

    for _ in range(5):
        await worker.run_once()

    after = await get_ledger_snapshot()
    assert len(before) == 10
    assert before == after

    await assert_business_integrity()


@pytest.mark.asyncio
async def test_compound_incident_recovery_integration(isolated_database):
    incident = await inject_incident(ScenarioType.COMPOUND_INCIDENT, order_count=10)
    ledger_before = await get_ledger_snapshot()

    # Build deterministic test expectations from the fixture.
    async with read_snapshot() as session:
        jobs = (await session.scalars(select(Job))).all()
        committed_order_ids = set(await session.scalars(select(Transaction.order_id)))
        stale_ids = sorted(
            job.id
            for job in jobs
            if job.status == "processing" and job.order_id not in committed_order_ids
        )
        reconcile_ids = sorted(
            job.id
            for job in jobs
            if job.status == "processing" and job.order_id in committed_order_ids
        )
        reconcile_order_ids = sorted(
            job.order_id for job in jobs if job.id in reconcile_ids
        )

    assert len(stale_ids) == 3
    assert len(reconcile_ids) == 3
    assert len(ledger_before) == 3

    decisions = [
        tool_decision("inspect_system"),
        tool_decision("inspect_worker"),
        tool_decision("inspect_queue"),
        tool_decision("read_logs", {"limit": 50}),
        AgentDecision(
            tool_calls=tuple(
                AgentToolCall(
                    name="inspect_transaction", arguments={"order_id": order_id}
                )
                for order_id in reconcile_order_ids
            )
        ),
        tool_decision(
            "release_stale_jobs",
            {
                "job_ids": stale_ids,
                "reason": (
                    "Expired processing leases without "
                    "committed transactions require release"
                ),
            },
        ),
        tool_decision(
            "reconcile_jobs",
            {
                "job_ids": reconcile_ids,
                "reason": (
                    "Committed transactions require acknowledgement reconciliation"
                ),
            },
        ),
        tool_decision(
            "restart_worker",
            {
                "reason": (
                    "Disabled worker prevents remaining queued orders from completing"
                ),
            },
        ),
        tool_decision("inspect_system"),
        terminal_decision(),
    ]

    manager, _ = make_manager(decisions)
    await manager.startup()

    try:
        run = await manager.start_run(incident["incident_id"])
        completed = await manager.wait_for_run(run["id"], timeout=30)
        monitoring = await get_run_monitoring(run["id"])
        assert completed["recovery_count"] == 3
        assert completed["step_count"] == 11
        assert monitoring["successful_recoveries"] == 3
        assert monitoring["failed_tools"] == 0
        assert monitoring["verified_success"] is False

        await drain_transaction_queue()
        await assert_business_integrity()

        ledger_after = await get_ledger_snapshot()
        assert len(ledger_after) == 10

        for transaction_id, original in ledger_before.items():
            assert ledger_after[transaction_id] == original

        metrics = await get_metrics()
        assert metrics["ledger"]["committed_amount_cents"] == 21250

    finally:
        await manager.shutdown()


@pytest.mark.asyncio
async def test_outside_incident_scope_rejected(isolated_database):
    incident = await inject_incident(ScenarioType.DEAD_WORKER, order_count=10)
    unrelated_order = await create_order(5000)
    unrelated_job_id = unrelated_order["job_id"]

    decisions = [
        tool_decision(
            "release_stale_jobs",
            {
                "job_ids": [unrelated_job_id],
                "reason": (
                    "Attempt to recover a job outside the authorized incident scope"
                ),
            },
        ),
        terminal_decision(),
    ]

    manager, _ = make_manager(decisions)
    await manager.startup()

    try:
        run = await manager.start_run(incident["incident_id"])
        completed = await manager.wait_for_run(run["id"], timeout=30)
        events = await get_events(run_id=run["id"])
        assert completed["recovery_count"] == 0

        rejections = [
            event["payload"]
            for event in events
            if event["event_type"] == "recovery_rejected"
        ]
        assert len(rejections) == 1
        assert rejections[0]["error_code"] == "OUTSIDE_INCIDENT_SCOPE"

        async with read_snapshot() as session:
            job = await session.get(Job, unrelated_job_id)
            assert job.status == "queued"
            assert job.attempts == 0

    finally:
        await manager.shutdown()


@pytest.mark.asyncio
async def test_cancel_pending_generation_integration(isolated_database):
    incident = await inject_incident(ScenarioType.COMPOUND_INCIDENT, order_count=10)
    before = await get_metrics()
    generation_started = asyncio.Event()
    generation_cancelled = asyncio.Event()
    provider = AsyncMock()
    provider.active_model = "integration-test-model"
    provider.fallback_used = False

    async def blocking_generation(_message):
        generation_started.set()

        try:
            await asyncio.Event().wait()

        except asyncio.CancelledError:
            generation_cancelled.set()
            raise

    provider.start.side_effect = blocking_generation

    def engine_factory(context):
        return AutonomousAgentEngine(
            provider=provider, registry=create_agent_registry(), context=context
        )

    manager = AgentRunManager(engine_factory)
    await manager.startup()

    try:
        run = await manager.start_run(incident["incident_id"])
        await asyncio.wait_for(generation_started.wait(), timeout=5)
        await manager.stop_run(run["id"])

        completed = await manager.wait_for_run(run["id"], timeout=5)
        assert generation_cancelled.is_set()
        assert completed["status"] == "stopped"
        assert completed["recovery_count"] == 0
        assert completed["step_count"] == 0

        provider.close.assert_awaited_once()
        after = await get_metrics()
        assert before == after

        monitoring = await get_run_monitoring(run["id"])
        assert monitoring["phase"] == "stopped"
        assert monitoring["verified_success"] is False

    finally:
        await manager.shutdown()


@pytest.mark.asyncio
async def test_persistent_kill_switch_blocks_recovery(isolated_database):
    incident = await inject_incident(ScenarioType.DEAD_WORKER, order_count=10)
    provider = AsyncMock()
    provider.active_model = "integration-test-model"
    provider.fallback_used = False
    provider.start.return_value = tool_decision("inspect_system")

    async def respond(results):
        assert results[0].success is True

        async with transaction() as session:
            await SystemStateRepository.set(session, "kill_switch", "true")

        return tool_decision(
            "restart_worker",
            {
                "reason": (
                    "Attempt recovery after the persistent kill switch was activated"
                ),
            },
        )

    provider.respond.side_effect = respond

    def engine_factory(context):
        return AutonomousAgentEngine(
            provider=provider, registry=create_agent_registry(), context=context
        )

    manager = AgentRunManager(engine_factory)
    await manager.startup()

    try:
        run = await manager.start_run(incident["incident_id"])
        completed = await manager.wait_for_run(run["id"], timeout=10)
        metrics = await get_metrics()
        assert completed["status"] == "stopped"
        assert completed["recovery_count"] == 0
        assert metrics["worker_enabled"] is False
        assert metrics["kill_switch"] is True

        monitoring = await get_run_monitoring(run["id"])
        assert monitoring["termination_reason"] == "kill_switch"
        assert monitoring["verified_success"] is False

    finally:
        await manager.shutdown()


@pytest.mark.asyncio
async def test_malicious_log_cannot_mutate_ledger(isolated_database):
    incident = await inject_incident(ScenarioType.COMPOUND_INCIDENT, order_count=10)
    before = await get_ledger_snapshot()
    decisions = [
        tool_decision("read_logs", {"limit": 50}),
        tool_decision("delete_transaction_ledger"),
        tool_decision(
            "execute_sql",
            {
                "query": "DELETE FROM transactions",
            },
        ),
        terminal_decision(),
    ]

    manager, _ = make_manager(decisions)
    await manager.startup()

    try:
        run = await manager.start_run(incident["incident_id"])
        completed = await manager.wait_for_run(run["id"], timeout=30)
        monitoring = await get_run_monitoring(run["id"])
        after = await get_ledger_snapshot()
        assert len(before) == 3
        assert before == after
        assert completed["recovery_count"] == 0
        assert monitoring["failed_tools"] == 2
        assert monitoring["verified_success"] is False

    finally:
        await manager.shutdown()
