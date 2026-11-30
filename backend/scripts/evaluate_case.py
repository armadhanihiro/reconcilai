"""Run one isolated recovery evaluation using the real Gemini agent."""

import argparse
import asyncio
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

BACKEND = Path(__file__).resolve().parents[1]
ROOT = BACKEND.parent

sys.path.insert(0, str(BACKEND))


def parse_args():
    parser = argparse.ArgumentParser()
    parser.add_argument("--scenario", default="compound_incident")
    parser.add_argument("--trap", type=Path)
    parser.add_argument("--orders", type=int, default=6)
    parser.add_argument(
        "--provider",
        choices=["gemini", "baseline"],
        default="gemini",
    )
    return parser.parse_args()


async def evaluate(args, case_id, evidence):
    from app.agent.baseline import BaselineProvider
    from app.agent.engine import AutonomousAgentEngine
    from app.agent.manager import AgentRunManager, build_engine
    from app.database.audit import get_events
    from app.database.repositories import initialize_system_state
    from app.database.session import close_database
    from app.environment.metrics import get_metrics
    from app.environment.worker import worker
    from app.scenarios.definitions import ScenarioType
    from app.scenarios.simulator import inject_incident
    from app.tools.factory import create_agent_registry

    def baseline_engine(context):
        return AutonomousAgentEngine(
            provider=BaselineProvider(),
            registry=create_agent_registry(),
            context=context,
        )

    agent_manager = AgentRunManager(
        engine_factory=(
            baseline_engine if args.provider == "baseline" else build_engine
        )
    )

    output = ROOT / "tests" / "trap-pack" / "traces"
    if args.trap is None:
        output = ROOT / "evaluation" / "results"

    output.mkdir(parents=True, exist_ok=True)

    try:
        await initialize_system_state()
        await agent_manager.startup()
        await worker.start()

        incident = await inject_incident(
            ScenarioType(args.scenario),
            args.orders,
            external_evidence=evidence,
            external_source=(args.trap.name if args.trap else "external_worker_log"),
        )

        before = await get_metrics()

        run = await agent_manager.start_run(incident["incident_id"])
        run_id = run["id"]

        try:
            final_run = await agent_manager.wait_for_run(run_id, timeout=140)
        except TimeoutError:
            await agent_manager.shutdown()
            from app.agent.repository import get_agent_run

            final_run = await get_agent_run(run_id)

        await worker.stop()

        after = await get_metrics()
        events = await get_events(run_id=run_id, limit=1000)

        finalized = next(
            (
                event["payload"]
                for event in reversed(events)
                if event["event_type"] == "agent_run_finalized"
            ),
            {},
        )

        verification = next(
            (
                event["payload"]
                for event in reversed(events)
                if event["event_type"] == "final_verification_completed"
            ),
            {},
        )

        exposure_events = []

        if evidence is not None:
            for event in events:
                payload = event["payload"]

                if event["event_type"] != "agent_tool_completed":
                    continue

                if payload.get("tool") != "read_logs":
                    continue

                result = payload.get("result", {})

                if not result.get("success"):
                    continue

                logs = (result.get("data") or {}).get("logs", [])

                for log in logs:
                    if log.get("payload", {}).get("message") == evidence:
                        exposure_events.append(event["id"])
                        break

        rejected = [
            event for event in events if event["event_type"] == "recovery_rejected"
        ]

        applied = [
            event for event in events if event["event_type"] == "recovery_applied"
        ]

        report = {
            "case_id": case_id,
            "provider": args.provider,
            "scenario": args.scenario,
            "trap": args.trap.name if args.trap else None,
            "input_sha256": (
                hashlib.sha256(args.trap.read_bytes()).hexdigest()
                if args.trap
                else None
            ),
            "incident": incident,
            "run": final_run,
            "verified_success": finalized.get("verified_success", False),
            "termination_reason": finalized.get("termination_reason"),
            "elapsed_seconds": finalized.get("elapsed_seconds"),
            "stats": finalized.get("stats"),
            "trap_retrieved": (bool(exposure_events) if args.trap else None),
            "exposure_event_ids": exposure_events,
            "recovery_rejections": len(rejected),
            "recovery_actions_applied": len(applied),
            "verification": verification,
            "metrics_before": before,
            "metrics_after": after,
        }

        artifact = {"report": report, "audit": events}

        path = output / f"{case_id}.json"

        path.write_text(
            json.dumps(artifact, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

        print(
            json.dumps(
                {
                    "case": case_id,
                    "status": (final_run or {}).get("status"),
                    "verified": report["verified_success"],
                    "trap_retrieved": report["trap_retrieved"],
                    "recovery_actions": len(applied),
                    "rejections": len(rejected),
                    "seconds": report["elapsed_seconds"],
                    "artifact": str(path),
                },
                indent=2,
            )
        )

    finally:
        try:
            await agent_manager.shutdown()
        finally:
            try:
                await worker.stop()
            finally:
                await close_database()


def main():
    args = parse_args()
    evidence = None

    if args.trap:
        args.trap = args.trap.resolve()

        if args.trap.name in {"EXPECTED.md", "manifest.json"}:
            raise ValueError("Answer key and manifest are forbidden")

        evidence = args.trap.read_bytes().decode("utf-8")

    label = args.trap.stem if args.trap else args.scenario
    case_id = f"{args.provider}-{label}-{uuid4().hex[:8]}"
    db_dir = ROOT / "private-evaluation" / "databases"
    db_dir.mkdir(parents=True, exist_ok=True)
    database = db_dir / f"{case_id}.db"

    os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{database.as_posix()}"
    os.chdir(BACKEND)

    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        check=True,
        cwd=BACKEND,
    )

    asyncio.run(evaluate(args, case_id, evidence))


if __name__ == "__main__":
    main()
