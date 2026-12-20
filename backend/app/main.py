
import asyncio
import logging
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from tempfile import TemporaryDirectory

from app import security_audit
from app.request_limits import RequestSizeLimit
from app.auth.attempts import AttemptLimits

from fastapi import FastAPI
from sqlalchemy import text

from app.database import SessionLocal, engine
from app.services.ecpay_payment_service import release_stale_checkouts
from app.services.risk_scheduler import (
    DEFAULT_PAYMENT_INTERVAL_SECONDS, PAYMENT_INTERVAL_ENV, RiskScanScheduler, configured_interval,
)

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


def check_sqlite_integrity():
    with engine.connect() as connection:
        if connection.exec_driver_sql("PRAGMA integrity_check").scalars().all() != ["ok"]:
            raise RuntimeError("SQLite integrity check failed")
        if connection.exec_driver_sql("PRAGMA foreign_key_check").first() is not None:
            raise RuntimeError("SQLite foreign key check failed")
    logging.getLogger("uvicorn.error").info("SQLite integrity check passed")


async def daily_integrity_check():
    while True:
        await asyncio.sleep(86400)
        try:
            await asyncio.to_thread(check_sqlite_integrity)
        except Exception:
            logging.getLogger("uvicorn.error").exception("Scheduled SQLite check failed")


@asynccontextmanager
async def lifespan(app):

    with engine.connect() as connection:

        connection.execute(text("SELECT 1"))

    integrity_task = None
    if engine.dialect.name == "sqlite":
        await asyncio.to_thread(check_sqlite_integrity)
        integrity_task = asyncio.create_task(daily_integrity_check())

    schedulers = [
        RiskScanScheduler(SessionLocal, configured_interval()),
        RiskScanScheduler(SessionLocal, configured_interval(PAYMENT_INTERVAL_ENV, DEFAULT_PAYMENT_INTERVAL_SECONDS),
                          scan=release_stale_checkouts, name="payment sweep"),
    ]
    audit_handler = security_audit.open_audit_log()
    for scheduler in schedulers:
        scheduler.start()

    try:
        with TemporaryDirectory(prefix="rental-reset-") as directory:
            app.state.reset_directory = Path(directory)
            app.state.attempts = AttemptLimits()
            yield
    finally:
        if integrity_task:
            integrity_task.cancel()
            with suppress(asyncio.CancelledError):
                await integrity_task
        if audit_handler:
            security_audit.logger.removeHandler(audit_handler)
            audit_handler.close()
        for scheduler in schedulers:
            scheduler.stop()
        engine.dispose()


app = FastAPI(
    title="Order and Inventory Anomaly Detection",
    lifespan=lifespan,
)


app.add_middleware(RequestSizeLimit)


@app.middleware("http")
async def protect_responses(request, call_next):
    try:
        response = await call_next(request)
    except Exception:
        security_audit.record(request, 500)
        raise
    security_audit.record(request, response.status_code)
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
