"""REST API for autonomous agent execution and monitoring."""

from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from app.agent.manager import agent_manager
from app.agent.monitoring import get_run_monitoring
from app.agent.repository import (
    AgentRunConflictError,
    IncidentNotFoundError,
    get_active_agent_run,
    get_agent_run,
    list_agent_runs,
)
from app.agent.streaming import stream_run_events
from app.database.audit import get_events

router = APIRouter(prefix="/api/agent", tags=["Agent"])


class StartRunRequest(BaseModel):
    """Request to investigate an existing incident."""

    model_config = ConfigDict(extra="forbid")
    incident_id: str = Field(
        min_length=36,
        max_length=36,
        strict=True,
        pattern=(
            r"^[0-9a-fA-F]{8}-"
            r"[0-9a-fA-F]{4}-"
            r"[0-9a-fA-F]{4}-"
            r"[0-9a-fA-F]{4}-"
            r"[0-9a-fA-F]{12}$"
        ),
    )


@router.post("/runs", status_code=202)
async def start_run(request: StartRunRequest):
    """Start an autonomous background execution."""
    try:
        return await agent_manager.start_run(request.incident_id)

    except IncidentNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    except AgentRunConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/runs")
async def get_runs(
    incident_id: str | None = None, limit: Annotated[int, Query(ge=1, le=1000)] = 100
):
    """List persisted execution history."""
    return await list_agent_runs(incident_id=incident_id, limit=limit)


@router.get("/runs/active")
async def get_active_run():
    """Retrieve current persistent and runtime state."""
    run = await get_active_agent_run()

    return {
        "active": run is not None,
        "runtime_running": agent_manager.is_running,
        "runtime_run_id": agent_manager.active_run_id,
        "run": run,
    }


@router.get("/runs/{run_id}")
async def get_run(run_id: str):
    """Retrieve one persisted agent run."""
    run = await get_agent_run(run_id)

    if run is None:
        raise HTTPException(status_code=404, detail="Agent run not found")

    return run


@router.get("/runs/{run_id}/audit")
async def get_run_audit(
    run_id: str,
    limit: Annotated[int, Query(ge=1, le=1000)] = 100,
    after_id: Annotated[int | None, Query(ge=0)] = None,
):
    """Retrieve execution trace with incremental polling."""
    run = await get_agent_run(run_id)

    if run is None:
        raise HTTPException(status_code=404, detail="Agent run not found")

    return await get_events(run_id=run_id, limit=limit, after_id=after_id)


@router.post("/runs/{run_id}/stop", status_code=202)
async def stop_run(run_id: str):
    """Request cooperative cancellation."""
    run = await get_agent_run(run_id)

    if run is None:
        raise HTTPException(status_code=404, detail="Agent run not found")

    try:
        return await agent_manager.stop_run(run_id)

    except AgentRunConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/runs/{run_id}/monitoring")
async def get_monitoring(run_id: str):
    """Retrieve persistent execution monitoring."""
    monitoring = await get_run_monitoring(run_id)

    if monitoring is None:
        raise HTTPException(status_code=404, detail="Agent run not found")

    return monitoring


@router.get("/runs/{run_id}/stream")
async def stream_agent_run(
    run_id: str, request: Request, after_id: int = Query(default=0, ge=0)
):
    run = await get_agent_run(run_id)

    if run is None:
        raise HTTPException(status_code=404, detail="Agent run not found")

    last_event_id = request.headers.get("last-event-id")

    if last_event_id:
        try:
            header_cursor = int(last_event_id)

            if header_cursor < 0:
                raise ValueError

            after_id = max(after_id, header_cursor)
        except ValueError as exc:
            raise HTTPException(
                status_code=400, detail="Invalid Last-Event-ID"
            ) from exc

    return StreamingResponse(
        stream_run_events(request=request, run_id=run_id, after_id=after_id),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
        },
    )
