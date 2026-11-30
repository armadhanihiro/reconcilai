"""Operator-facing emergency safety controls."""

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from app.safety.emergency import EmergencyConflictError, emergency_controller

router = APIRouter(prefix="/api/safety", tags=["Safety"])


class EmergencyRequest(BaseModel):
    """Explicit operator justification."""

    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    reason: str = Field(min_length=3, max_length=500)


@router.get("/status")
async def safety_status():
    return await emergency_controller.status()


@router.post("/kill-switch")
async def activate_kill_switch(request: EmergencyRequest):
    return await emergency_controller.activate(request.reason)


@router.post("/reset")
async def reset_kill_switch(request: EmergencyRequest):
    try:
        return await emergency_controller.reset(request.reason)

    except EmergencyConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
