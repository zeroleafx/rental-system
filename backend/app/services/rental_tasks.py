from datetime import datetime, timedelta
from typing import Literal

from sqlalchemy import select

from app.models import Booking, Rental

TodayTask = Literal["pickup", "return"]
TAIPEI_OFFSET = timedelta(hours=8)


def taipei_day_start(now: datetime) -> datetime:
    return (now + TAIPEI_OFFSET).replace(hour=0, minute=0, second=0, microsecond=0) - TAIPEI_OFFSET


def today_rental_task(task: TodayTask, day_start: datetime):
    day_end = day_start + timedelta(days=1)
    rentals = select(Rental.rental_id).where(Rental.booking_id == Booking.booking_id)
    if task == "pickup":
        return (Booking.status == "confirmed") & rentals.where(
            Rental.status == "confirmed", Rental.start_at >= day_start, Rental.start_at < day_end
        ).exists()
    return rentals.where(
        Rental.status == "checked_out", Rental.end_at >= day_start, Rental.end_at < day_end
    ).exists()
