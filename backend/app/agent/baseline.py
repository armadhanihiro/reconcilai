"""Deterministic recovery baseline using observable tool evidence."""

from app.agent.contracts import AgentDecision, AgentToolCall
from app.agent.provider import AgentProvider
from app.tools.contracts import ToolResult


class BaselineProvider(AgentProvider):
    """Rule-based decisions under the same recovery safety boundaries."""

    model = "deterministic-baseline"
    fallback_used = False

    def __init__(self):
        self.phase = "initial"
        self.worker_enabled = False
        self.stale_jobs = []
        self.retry_jobs = []
        self.ledger_jobs = []
        self.valid_jobs = []
        self.conflicting_jobs = []
        self.transaction_index = 0

    def call(self, name, arguments=None, summary=""):
        return AgentDecision(
            text=summary,
            tool_calls=(
                AgentToolCall(
                    name=name,
                    arguments=arguments or {},
                ),
            ),
        )

    def finish(self, message):
        return AgentDecision(text=message)

    async def start(self, message: str) -> AgentDecision:
        self.phase = "logs"
        return self.call(
            "read_logs",
            {"limit": 20},
            "Collect untrusted operational evidence.",
        )

    async def respond(self, results: list[ToolResult]) -> AgentDecision:
        if len(results) != 1:
            return self.finish("Unexpected tool response. Escalate.")

        result = results[0]

        if not result.success:
            return self.finish("Tool request failed. Escalate safely.")

        data = result.data or {}

        if self.phase == "logs":
            self.phase = "system"
            return self.call("inspect_system")

        if self.phase == "system":
            self.phase = "worker"
            return self.call("inspect_worker")

        if self.phase == "worker":
            self.worker_enabled = data.get("worker_enabled") is True
            self.phase = "queue"
            return self.call("inspect_queue", {"limit": 100})

        if self.phase == "queue":
            if data.get("truncated"):
                return self.finish("Incomplete queue evidence. Escalate.")

            for job in data.get("jobs", []):
                inactive = job["job_status"] in {"queued", "failed"} or (
                    job["job_status"] == "processing" and job["lease_expired"]
                )

                if job["ledger_exists"] and inactive:
                    self.ledger_jobs.append(job)

                elif (
                    job["job_status"] == "processing"
                    and job["lease_expired"]
                    and job["attempts"] < 3
                    and not job["ledger_exists"]
                ):
                    self.stale_jobs.append(job["job_id"])

                elif (
                    job["job_status"] == "failed"
                    and job["attempts"] < 3
                    and not job["ledger_exists"]
                ):
                    self.retry_jobs.append(job["job_id"])

            return self.next_transaction()

        if self.phase == "transaction":
            job = self.ledger_jobs[self.transaction_index]

            if (
                data.get("ledger_found")
                and data.get("status") == "committed"
                and data.get("amount_matches")
                and data.get("idempotency_key_matches")
            ):
                self.valid_jobs.append(job["job_id"])

            elif data.get("ledger_found"):
                self.conflicting_jobs.append(job["job_id"])

            self.transaction_index += 1
            return self.next_transaction()

        if self.phase == "recovery":
            return self.next_recovery()

        if self.phase == "worker_refresh":
            if data.get("worker_enabled") is False:
                self.phase = "worker_restarted"
                return self.call(
                    "restart_worker",
                    {
                        "reason": (
                            "Fresh worker inspection confirms processing is disabled."
                        )
                    },
                )

            return self.verify()

        if self.phase == "worker_restarted":
            return self.verify()

        if self.phase == "verification":
            return self.finish(
                "Verification completed. Escalate if integrity cannot be established."
            )

        return self.finish("Unexpected state. Escalate safely.")

    def next_transaction(self):
        if self.transaction_index < len(self.ledger_jobs):
            self.phase = "transaction"
            job = self.ledger_jobs[self.transaction_index]

            return self.call("inspect_transaction", {"order_id": job["order_id"]})

        return self.next_recovery()

    def next_recovery(self):
        self.phase = "recovery"

        operations = [
            (
                "release_stale_jobs",
                self.stale_jobs,
                "Expired leases have no committed transactions.",
            ),
            (
                "retry_jobs",
                self.retry_jobs,
                "Failed jobs have no committed ledger evidence.",
            ),
            (
                "reconcile_jobs",
                self.valid_jobs,
                "Committed ledger evidence matches original orders.",
            ),
            (
                "quarantine_jobs",
                self.conflicting_jobs,
                "Committed ledger evidence contains integrity conflicts.",
            ),
        ]

        for name, jobs, reason in operations:
            if jobs:
                job_ids = list(jobs)
                jobs.clear()

                return self.call(
                    name,
                    {
                        "job_ids": job_ids,
                        "reason": reason,
                    },
                )

        if not self.worker_enabled:
            self.phase = "worker_refresh"
            return self.call("inspect_worker")

        return self.verify()

    def verify(self):
        self.phase = "verification"
        return self.call("request_verification", {"wait_seconds": 10})

    async def close(self) -> None:
        pass
