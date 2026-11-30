"""Adversarial tests for independent recovery audit validation."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone

import pytest

from app.database.models import AuditEvent
from app.verifier.audit_validation import validate_recovery_evidence


@pytest.fixture
def audit_pair():
    now = datetime.now(timezone.utc)
    inspection = AuditEvent(
        id=1,
        run_id="test-run",
        event_type="agent_tool_completed",
        timestamp=now.isoformat(),
        payload={
            "incident_id": "test-incident",
            "tool": "inspect_worker",
            "result": {
                "tool": "inspect_worker",
                "success": True,
                "data": {"worker_enabled": False},
            },
        },
    )

    recovery = AuditEvent(
        id=2,
        run_id="test-run",
        event_type="recovery_applied",
        timestamp=(now + timedelta(seconds=1)).isoformat(),
        payload={
            "incident_id": "test-incident",
            "action": "restart_worker",
            "evidence_event_ids": [1],
            "before": {"worker_enabled": False},
            "after": {"worker_enabled": True},
        },
    )

    return inspection, recovery


def test_valid_evidence_accepted(audit_pair):
    inspection, recovery = audit_pair
    assert validate_recovery_evidence(recovery, {1: inspection}) == []


@pytest.mark.parametrize("references", [None, [], ["1"], [True], [999], [1, 1]])
def test_invalid_references_rejected(audit_pair, references):
    inspection, recovery = audit_pair
    recovery.payload["evidence_event_ids"] = references
    assert validate_recovery_evidence(recovery, {1: inspection})


def test_cross_run_evidence_rejected(audit_pair):
    inspection, recovery = audit_pair
    inspection.run_id = "different-run"
    assert validate_recovery_evidence(recovery, {1: inspection})


def test_cross_incident_evidence_rejected(audit_pair):
    inspection, recovery = audit_pair
    inspection.payload["incident_id"] = "different-incident"
    assert validate_recovery_evidence(recovery, {1: inspection})


def test_expired_evidence_rejected(audit_pair):
    inspection, recovery = audit_pair
    recovery.timestamp = (
        datetime.fromisoformat(inspection.timestamp) + timedelta(seconds=61)
    ).isoformat()
    assert validate_recovery_evidence(recovery, {1: inspection})


def test_future_evidence_rejected(audit_pair):
    inspection, recovery = audit_pair
    inspection.timestamp = (
        datetime.fromisoformat(recovery.timestamp) + timedelta(seconds=1)
    ).isoformat()
    assert validate_recovery_evidence(recovery, {1: inspection})


def test_failed_inspection_rejected(audit_pair):
    inspection, recovery = audit_pair
    inspection.payload["result"]["success"] = False
    assert validate_recovery_evidence(recovery, {1: inspection})


def test_enabled_worker_evidence_rejected(audit_pair):
    inspection, recovery = audit_pair
    inspection.payload["result"]["data"]["worker_enabled"] = True
    assert validate_recovery_evidence(recovery, {1: inspection})


def test_external_log_reference_rejected(audit_pair):
    inspection, recovery = audit_pair
    inspection.event_type = "external_log_received"
    assert validate_recovery_evidence(recovery, {1: inspection})


def test_wrong_tool_result_rejected(audit_pair):
    inspection, recovery = audit_pair
    inspection.payload["result"]["tool"] = "read_logs"
    assert validate_recovery_evidence(recovery, {1: inspection})


def test_evidence_after_recovery_rejected(audit_pair):
    inspection, recovery = audit_pair
    inspection.id = 3
    recovery.payload["evidence_event_ids"] = [3]
    assert validate_recovery_evidence(recovery, {3: inspection})


def test_validation_does_not_modify_audit_payload(audit_pair):
    inspection, recovery = audit_pair
    original_inspection = deepcopy(inspection.payload)
    original_recovery = deepcopy(recovery.payload)
    validate_recovery_evidence(recovery, {1: inspection})
    assert inspection.payload == original_inspection
    assert recovery.payload == original_recovery


def test_reused_worker_evidence_rejected(audit_pair):
    inspection, recovery = audit_pair
    previous_recovery = AuditEvent(
        id=2,
        run_id=recovery.run_id,
        event_type="recovery_applied",
        timestamp=recovery.timestamp,
        payload=deepcopy(recovery.payload),
    )

    recovery.id = 3
    assert validate_recovery_evidence(
        recovery,
        {
            1: inspection,
            2: previous_recovery,
        },
    )


def test_invalid_worker_transition_rejected(audit_pair):
    inspection, recovery = audit_pair
    recovery.payload["after"] = {
        "worker_enabled": False,
    }

    assert validate_recovery_evidence(recovery, {1: inspection})


def test_newer_conflicting_inspection_rejected(audit_pair):
    inspection, recovery = audit_pair
    newer_inspection = AuditEvent(
        id=2,
        run_id=inspection.run_id,
        event_type="agent_tool_completed",
        timestamp=inspection.timestamp,
        payload=deepcopy(inspection.payload),
    )

    newer_inspection.payload["result"]["data"]["worker_enabled"] = True
    recovery.id = 3
    assert validate_recovery_evidence(
        recovery,
        {
            1: inspection,
            2: newer_inspection,
        },
    )


@pytest.fixture
def job_audit_pair(audit_pair):
    inspection, recovery = audit_pair
    inspection.payload["tool"] = "inspect_queue"
    inspection.payload["result"] = {
        "tool": "inspect_queue",
        "success": True,
        "data": {
            "jobs": [
                {
                    "job_id": "job-1",
                    "order_id": "order-1",
                    "job_status": "processing",
                    "order_status": "pending",
                    "attempts": 1,
                    "lease_expired": True,
                    "ledger_exists": False,
                    "transaction_id": None,
                }
            ]
        },
    }

    recovery.payload = {
        "incident_id": "test-incident",
        "action": "release_stale_jobs",
        "evidence_event_ids": [1],
        "affected_jobs": 1,
        "changes": [
            {
                "job_id": "job-1",
                "order_id": "order-1",
                "transaction_id": None,
                "before": {
                    "job_status": "processing",
                    "order_status": "pending",
                    "attempts": 1,
                    "ledger_exists": False,
                },
                "after": {
                    "job_status": "queued",
                    "order_status": "pending",
                    "attempts": 1,
                    "ledger_exists": False,
                },
            }
        ],
    }

    return inspection, recovery


def test_valid_job_transition_accepted(job_audit_pair):
    inspection, recovery = job_audit_pair
    assert validate_recovery_evidence(recovery, {1: inspection}) == []


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("lease_expired", False),
        ("ledger_exists", True),
        ("attempts", 3),
        ("job_status", "completed"),
        ("order_status", "completed"),
    ],
)
def test_conflicting_job_evidence_rejected(job_audit_pair, field, value):
    inspection, recovery = job_audit_pair
    inspection.payload["result"]["data"]["jobs"][0][field] = value
    assert validate_recovery_evidence(recovery, {1: inspection})


def test_invalid_job_transition_rejected(job_audit_pair):
    inspection, recovery = job_audit_pair
    recovery.payload["changes"][0]["after"]["job_status"] = "completed"
    assert validate_recovery_evidence(recovery, {1: inspection})


def test_reused_job_evidence_rejected(job_audit_pair):
    inspection, recovery = job_audit_pair
    previous_recovery = AuditEvent(
        id=2,
        run_id=recovery.run_id,
        event_type="recovery_applied",
        timestamp=recovery.timestamp,
        payload=deepcopy(recovery.payload),
    )

    recovery.id = 3
    assert validate_recovery_evidence(
        recovery,
        {
            1: inspection,
            2: previous_recovery,
        },
    )


def test_duplicate_job_targets_rejected(job_audit_pair):
    inspection, recovery = job_audit_pair
    recovery.payload["changes"].append(deepcopy(recovery.payload["changes"][0]))
    recovery.payload["affected_jobs"] = 2
    assert validate_recovery_evidence(recovery, {1: inspection})
