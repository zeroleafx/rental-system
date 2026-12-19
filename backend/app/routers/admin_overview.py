from datetime import date, datetime, time, timedelta

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth.dependencies import require_roles
from app.auth.schemas import AuthenticatedUser, UserRole
from app.database import get_db
from app.models import Alert, Booking
from app.services import availability_service
from app.services.rental_tasks import TAIPEI_OFFSET, taipei_day_start, today_rental_task_time
from app.services.risk_service import unresolved_alerts

router = APIRouter(prefix="/api/v1/admin", tags=["admin-overview"])
TREND_DAYS = 7


class OrderTrendDay(BaseModel):
    date: date
    orders: int


class OverviewRead(BaseModel):
    date: date
    pending_pickups: int | None = None
    pending_returns: int | None = None
    pending_alerts: int | None = None
    order_trend: list[OrderTrendDay] | None = None


@router.get("/overview", response_model=OverviewRead)
def read_overview(
    identity: AuthenticatedUser = Depends(require_roles(UserRole.ADMIN, UserRole.OWNER)),
    db: Session = Depends(get_db),
):
    day_start = taipei_day_start(availability_service.utc_now())
    today = (day_start + TAIPEI_OFFSET).date()
    day_end = day_start + timedelta(days=1)
    start_date = today - timedelta(days=TREND_DAYS - 1)
    trend_start = datetime.combine(start_date, time.min) - TAIPEI_OFFSET
    overview = OverviewRead(date=today)

    if identity.role == UserRole.OWNER or "view_rentals" in identity.permissions:
        overview.pending_pickups = db.scalar(
            select(func.count()).select_from(Booking).where(today_rental_task_time("pickup", day_start).is_not(None))
        )
        overview.pending_returns = db.scalar(
            select(func.count()).select_from(Booking).where(today_rental_task_time("return", day_start).is_not(None))
        )
        local_date = func.date(Booking.created_at, "+8 hours")
        counts = dict(db.execute(
            select(local_date, func.count())
            .where(Booking.created_at >= trend_start, Booking.created_at < day_end)
            .group_by(local_date)
        ).tuples().all())
        dates = [start_date + timedelta(days=index) for index in range(TREND_DAYS)]
        overview.order_trend = [
            OrderTrendDay(date=day, orders=counts.get(day.isoformat(), 0)) for day in dates
        ]

    if identity.role == UserRole.OWNER or "view_risks" in identity.permissions:
        overview.pending_alerts = db.scalar(
            select(func.count()).select_from(Alert).where(unresolved_alerts())
        )

    return overview
