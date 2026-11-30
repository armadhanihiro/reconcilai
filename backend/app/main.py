from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.agent.manager import agent_manager
from app.api.agent import router as agent_router
from app.api.safety import router as safety_router
from app.config import settings
from app.database.audit import get_events
from app.database.models import Incident
from app.database.repositories import (
    SystemStateRepository,
    initialize_system_state,
    serialize_model,
)
from app.database.session import check_database, close_database, read_snapshot
from app.environment.metrics import get_metrics
from app.environment.orders import create_order, get_order, get_orders
from app.environment.worker import worker
from app.scenarios.definitions import SCENARIO_DEFINITIONS, ScenarioType
from app.scenarios.simulator import ScenarioConflictError, inject_incident


@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        await check_database()
        await initialize_system_state()
        await agent_manager.startup()

        async with read_snapshot() as session:
            kill_switch = await SystemStateRepository.get(
                session, "kill_switch", "true"
            )

        if kill_switch == "false":
            await worker.start()

        yield

    finally:
        try:
            await agent_manager.shutdown()

        finally:
            try:
                await worker.stop()

            finally:
                await close_database()


app = FastAPI(
    title=settings.app_name,
    description=("Autonomous Business Transaction Recovery Agent"),
    version=settings.app_version,
    lifespan=lifespan,
)
app.include_router(agent_router)
app.include_router(safety_router)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


class OrderRequest(BaseModel):
    amount_cents: int = Field(gt=0, le=1_000_000, strict=True)


class IncidentRequest(BaseModel):
    """Request to inject a controlled failure scenario."""

    scenario: ScenarioType
    order_count: int = Field(default=10, ge=3, le=100, strict=True)


@app.get("/api/health", tags=["System"])
async def health():
    try:
        await check_database()
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Database unavailable") from exc

    return {
        "status": "healthy",
        "service": settings.app_name,
        "version": settings.app_version,
        "database": "connected",
    }


@app.post("/api/orders", status_code=201, tags=["Orders"])
async def add_order(request: OrderRequest):
    return await create_order(request.amount_cents)


@app.get("/api/orders", tags=["Orders"])
async def list_orders():
    return await get_orders()


@app.get("/api/orders/{order_id}", tags=["Orders"])
async def order_details(order_id: str):
    order = await get_order(order_id)

    if order is None:
        raise HTTPException(status_code=404, detail="Order not found")

    return order


@app.get("/api/metrics", tags=["System"])
async def metrics():
    return await get_metrics()


@app.get("/api/audit", tags=["Audit"])
async def audit(
    run_id: str | None = None,
    limit: int = Query(default=100, ge=1, le=1000),
    after_id: int | None = Query(default=None, ge=0),
):
    return await get_events(run_id=run_id, limit=limit, after_id=after_id)


@app.get("/api/scenarios")
async def list_scenarios():
    """List supported sandbox failure scenarios."""
    return [
        {
            "id": scenario.value,
            **definition,
        }
        for scenario, definition in SCENARIO_DEFINITIONS.items()
    ]


@app.post("/api/incidents", status_code=201)
async def create_incident(request: IncidentRequest):
    """Inject a controlled business transaction failure."""
    try:
        return await inject_incident(
            scenario=request.scenario, order_count=request.order_count
        )
    except ScenarioConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.get("/api/incidents")
async def list_incidents():
    """Return recorded incidents."""
    async with read_snapshot() as session:
        result = await session.scalars(
            select(Incident).order_by(Incident.detected_at.desc())
        )
        return [serialize_model(incident) for incident in result.all()]


@app.get("/api/incidents/{incident_id}")
async def get_incident(incident_id: str):
    """Return a recorded incident."""
    async with read_snapshot() as session:
        incident = await session.get(Incident, incident_id)

        if incident is None:
            raise HTTPException(status_code=404, detail="Incident not found")

        return serialize_model(incident)
