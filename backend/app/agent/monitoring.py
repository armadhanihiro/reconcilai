"""Persistent execution monitoring and audit projections."""

from sqlalchemy import select

from app.database.models import AgentRun, AuditEvent
from app.database.repositories import serialize_model
from app.database.session import read_snapshot


async def get_run_monitoring(run_id: str) -> dict | None:
    """Build a consistent monitoring snapshot for one run."""
    async with read_snapshot() as session:
        run = await session.get(AgentRun, run_id)

        if run is None:
            return None

        result = await session.scalars(
            select(AuditEvent)
            .where(AuditEvent.run_id == run_id)
            .order_by(AuditEvent.id.asc())
        )
        events = result.all()

        monitoring = {
            "run": serialize_model(run),
            "phase": "initializing",
            "current_tool": None,
            "last_tool": None,
            "last_decision": None,
            "decision_count": 0,
            "successful_tools": 0,
            "failed_tools": 0,
            "recovery_attempts": 0,
            "successful_recoveries": 0,
            "usage": {
                "input_tokens": 0,
                "output_tokens": 0,
                "thinking_tokens": 0,
                "total_tokens": 0,
            },
            "model": None,
            "fallback_used": False,
            "provider_retries": 0,
            "last_provider_retry": None,
            "fallback_event": None,
            "estimated_cost_usd": None,
            "cost_estimation_complete": False,
            "priced_decisions": 0,
            "unpriced_decisions": 0,
            "termination_reason": None,
            "verified_success": False,
            "last_event_id": None,
            "last_event_at": None,
        }

        estimated_cost_total = 0.0

        for event in events:
            payload = event.payload
            monitoring["last_event_id"] = event.id
            monitoring["last_event_at"] = event.timestamp

            if event.event_type == "agent_execution_started":
                monitoring["phase"] = "investigating"

            elif event.event_type == "agent_decision":
                cost = payload.get("estimated_cost_usd")
                if isinstance(cost, (int, float)) and not isinstance(cost, bool):
                    estimated_cost_total += cost
                    monitoring["priced_decisions"] += 1
                else:
                    monitoring["unpriced_decisions"] += 1

                monitoring["phase"] = "deciding"
                monitoring["decision_count"] += 1
                monitoring["last_decision"] = payload.get("summary")
                monitoring["usage"].update(payload.get("cumulative_usage", {}))

                if payload.get("model") is not None:
                    monitoring["model"] = payload["model"]

                if payload.get("fallback_used"):
                    monitoring["fallback_used"] = True

            elif event.event_type == "agent_tool_requested":
                monitoring["phase"] = "executing_tool"
                monitoring["current_tool"] = {
                    "step": payload.get("step"),
                    "name": payload.get("tool"),
                    "arguments": payload.get("arguments", {}),
                    "recovery": payload.get("recovery", False),
                    "started_at": event.timestamp,
                }

                if payload.get("recovery"):
                    monitoring["recovery_attempts"] += 1

            elif event.event_type == "agent_tool_completed":
                tool_result = payload.get("result", {})
                success = tool_result.get("success", False)
                monitoring["last_tool"] = {
                    "step": payload.get("step"),
                    "name": payload.get("tool"),
                    "success": success,
                    "result": tool_result,
                    "finished_at": event.timestamp,
                }

                if success:
                    monitoring["successful_tools"] += 1

                    if payload.get("recovery"):
                        monitoring["successful_recoveries"] += 1

                else:
                    monitoring["failed_tools"] += 1

                monitoring["current_tool"] = None
                monitoring["phase"] = "investigating"

            elif event.event_type == "provider_retry":
                monitoring["provider_retries"] += 1
                monitoring["phase"] = "provider_retry"
                monitoring["last_provider_retry"] = {
                    **payload,
                    "timestamp": event.timestamp,
                }
                monitoring["model"] = payload.get("model", monitoring["model"])

            elif event.event_type == "provider_fallback":
                monitoring["phase"] = "provider_fallback"
                monitoring["fallback_used"] = True
                monitoring["fallback_event"] = {
                    **payload,
                    "timestamp": event.timestamp,
                }
                monitoring["model"] = payload.get("to_model")

            elif event.event_type == "agent_execution_finished":
                monitoring["phase"] = "finalizing"
                monitoring["termination_reason"] = payload.get("reason")

            elif event.event_type == "agent_run_finalized":
                monitoring["termination_reason"] = payload.get("termination_reason")
                monitoring["verified_success"] = (
                    run.status == "succeeded"
                    and payload.get("verified_success") is True
                )

        if run.status != "running":
            monitoring["phase"] = run.status
            monitoring["current_tool"] = None

        monitoring["cost_estimation_complete"] = (
            monitoring["priced_decisions"] > 0 and monitoring["unpriced_decisions"] == 0
        )
        if monitoring["cost_estimation_complete"]:
            monitoring["estimated_cost_usd"] = round(estimated_cost_total, 10)

        return monitoring
