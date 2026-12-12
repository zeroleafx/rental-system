
from datetime import datetime

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from app.models import Booking, Payment, Rental


# 只有這兩種付款狀態允許直接釋放預約

RELEASABLE_PAYMENT_STATUSES = (
    "failed",
    "expired",
)


# 判斷訂單是否存在需要確認的付款紀錄

def payment_requires_review_condition():

    return (
        select(Payment.payment_id)
        .where(
            Payment.booking_id == Booking.booking_id,
            Payment.status.not_in(
                RELEASABLE_PAYMENT_STATUSES
            ),
        )
        .correlate(Booking)
        .exists()
    )


# 判斷指定訂單是否存在金流疑慮

def has_payment_requiring_review(
    db: Session,
    booking_id: int,
) -> bool:

    payment_id = db.scalar(
        select(Payment.payment_id)
        .where(
            Payment.booking_id == booking_id,
            Payment.status.not_in(
                RELEASABLE_PAYMENT_STATUSES
            ),
        )
        .limit(1)
    )

    return payment_id is not None


# 確認訂單至少具有一筆 Rental

def has_rentals_condition():

    return (
        select(Rental.rental_id)
        .where(
            Rental.booking_id == Booking.booking_id
        )
        .correlate(Booking)
        .exists()
    )


# 檢查是否存在非 pending 的租借項目

def non_pending_rental_condition():

    return (
        select(Rental.rental_id)
        .where(
            Rental.booking_id == Booking.booking_id,
            Rental.status != "pending",
        )
        .correlate(Booking)
        .exists()
    )


# 統一判斷訂單是否可以安全逾期

def safely_expirable_booking_condition(
    now: datetime,
):

    return and_(
        Booking.status == "pending_payment",

        Booking.payment_deadline_at.is_not(None),

        Booking.payment_deadline_at <= now,

        ~payment_requires_review_condition(),

        has_rentals_condition(),

        ~non_pending_rental_condition(),
    )


# 檢查指定訂單是否可以安全逾期

def can_safely_expire_booking(
    db: Session,
    booking_id: int,
    now: datetime,
) -> bool:

    result = db.scalar(
        select(Booking.booking_id)
        .where(
            Booking.booking_id == booking_id,
            safely_expirable_booking_condition(now),
        )
    )

    return result is not None
