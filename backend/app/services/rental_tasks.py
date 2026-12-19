from datetime import datetime, timedelta
from typing import Literal

from sqlalchemy import func, select

from app.models import Booking, Rental

TodayTask = Literal["pickup", "return"]
TAIPEI_OFFSET = timedelta(hours=8)


def taipei_day_start(now: datetime) -> datetime:
    return (now + TAIPEI_OFFSET).replace(hour=0, minute=0, second=0, microsecond=0) - TAIPEI_OFFSET


def today_rental_task_time(task: TodayTask, day_start: datetime):
    day_end = day_start + timedelta(days=1)
    if task == "pickup":
        scheduled_at, status = Rental.start_at, "confirmed"
    else:
        scheduled_at, status = Rental.end_at, "checked_out"

    query = select(func.min(scheduled_at)).where(
        Rental.booking_id == Booking.booking_id,
        Rental.status == status,
        scheduled_at >= day_start,
        scheduled_at < day_end,
    )
    if task == "pickup":
        query = query.where(Booking.status.in_(("confirmed", "cancel_rejected")))
    return query.correlate(Booking).scalar_subquery()
