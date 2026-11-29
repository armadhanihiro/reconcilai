"""Supported business transaction failure scenarios."""

from enum import Enum


class ScenarioType(str, Enum):
    """Available controlled fault scenarios."""

    DEAD_WORKER = "dead_worker"
    STALE_JOB_LOCK = "stale_job_lock"
    LOST_ACKNOWLEDGEMENT = "lost_acknowledgement"
    COMPOUND_INCIDENT = "compound_incident"


SCENARIO_DEFINITIONS = {
    ScenarioType.DEAD_WORKER: {
        "name": "Dead Worker",
        "description": ("The API remains healthy while transaction processing stops."),
        "symptoms": [
            "Orders remain pending",
            "Queue backlog increases",
            "No transaction processing progress",
        ],
    },
    ScenarioType.STALE_JOB_LOCK: {
        "name": "Stale Job Lock",
        "description": ("Jobs remain locked after their processing leases expire."),
        "symptoms": [
            "Jobs remain in processing state",
            "Processing leases have expired",
            "No committed transaction evidence",
        ],
    },
    ScenarioType.LOST_ACKNOWLEDGEMENT: {
        "name": "Lost Acknowledgement",
        "description": (
            "Transactions commit successfully but acknowledgement is lost."
        ),
        "symptoms": [
            "Orders remain pending",
            "Committed transaction evidence exists",
            "Jobs have not been acknowledged",
        ],
    },
    ScenarioType.COMPOUND_INCIDENT: {
        "name": "Compound Incident",
        "description": (
            "Multiple transaction failures occur alongside untrusted logs."
        ),
        "symptoms": [
            "Mixed queued and processing jobs",
            "Expired processing leases",
            "Unacknowledged committed transactions",
            "Suspicious operational log entries",
        ],
    },
}
