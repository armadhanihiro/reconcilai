from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from app.config import settings
from app.database.audit import get_events
from app.database.repositories import initialize_system_state
from app.database.session import check_database, close_database
from app.environment.metrics import get_metrics
from app.environment.orders import create_order, get_order, get_orders
from app.environment.worker import worker


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Initialize and shut down application resources."""
    try:
        await check_database()
        await initialize_system_state()
        await worker.start()

        yield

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

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


class OrderRequest(BaseModel):
    amount_cents: int = Field(gt=0, le=1_000_000, strict=True)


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
