
from contextlib import asynccontextmanager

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
        yield
    finally:
        scheduler.stop()
        engine.dispose()


app = FastAPI(
    title="Order and Inventory Anomaly Detection",
    lifespan=lifespan,
)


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
