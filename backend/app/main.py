
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from app.auth.attempts import AttemptLimits

from fastapi import FastAPI
from sqlalchemy import text

from app.database import SessionLocal, engine
from app.services.risk_scheduler import RiskScanScheduler, configured_interval

from app.routers import (
    admin_accounts,
    admin_bookings,
    admin_overview,
    auth_session,
    availability,
    bookings,
    equipment,
    equipment_units,
    risks,
    maintenance_risks,
    payments,
    support,
)


@asynccontextmanager
async def lifespan(app):

    with engine.connect() as connection:

        connection.execute(text("SELECT 1"))

    scheduler = RiskScanScheduler(SessionLocal, configured_interval())
    scheduler.start()

    try:
        with TemporaryDirectory(prefix="rental-reset-") as directory:
            app.state.reset_directory = Path(directory)
            app.state.attempts = AttemptLimits()
            yield
    finally:
        scheduler.stop()
        engine.dispose()


app = FastAPI(
    title="Order and Inventory Anomaly Detection",
    lifespan=lifespan,
)


@app.middleware("http")
async def protect_responses(request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


app.include_router(auth_session.router)
app.include_router(equipment.router)
# 把器材模組的路由掛到 FastAPI。
# 前端查詢器材列表與詳情時，才會由這組路由接收請求。

app.include_router(equipment_units.router)

app.include_router(availability.router)

app.include_router(bookings.router)

app.include_router(admin_accounts.router)
app.include_router(admin_bookings.router)
app.include_router(admin_overview.router)
app.include_router(risks.router)
app.include_router(maintenance_risks.router)
app.include_router(payments.router)
app.include_router(support.router)
app.include_router(support.admin_router)


@app.get("/api/health")
def health():

    with engine.connect() as connection:

        connection.execute(text("SELECT 1"))

    return {
        "status": "ok",
        "database": "connected",
    }
