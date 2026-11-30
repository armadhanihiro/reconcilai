import asyncio
import json
from collections.abc import AsyncIterator

from fastapi import Request

from app.agent.repository import get_agent_run
from app.database.audit import get_events


async def stream_run_events(
    request: Request, run_id: str, after_id: int = 0
) -> AsyncIterator[str]:
    cursor = after_id
    idle_ticks = 0
    yield "retry: 1000\n\n"

    while not await request.is_disconnected():
        events = await get_events(run_id=run_id, after_id=cursor, limit=100)

        for event in events:
            if await request.is_disconnected():
                return

            cursor = event["id"]
            payload = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
            yield (f"id: {cursor}\nevent: audit\ndata: {payload}\n\n")

        if events:
            idle_ticks = 0
            continue

        run = await get_agent_run(run_id)

        if run is None:
            yield 'event: stream_error\ndata: {"error":"Run not found"}\n\n'
            return

        if run["status"] != "running":
            # Drain events committed during the status check.
            remaining = await get_events(run_id=run_id, after_id=cursor, limit=100)

            if remaining:
                continue

            payload = json.dumps(
                {
                    "run_id": run_id,
                    "status": run["status"],
                    "last_event_id": cursor,
                }
            )

            yield f"event: complete\ndata: {payload}\n\n"
            return

        idle_ticks += 1

        if idle_ticks >= 20:
            yield ": heartbeat\n\n"
            idle_ticks = 0

        await asyncio.sleep(0.25)
