
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from app.models import (
    Booking,
    Equipment,
    EquipmentUnit,
    Rental,
)
from app.services.payment_guard_service import (
    safely_expirable_booking_condition,
)

OCCUPYING_BOOKING_STATUSES = (
    "pending_payment",
    "payment_verifying",
    "confirmed",
    "cancel_requested",
    "cancel_rejected",
    "refunding",
)

OCCUPYING_RENTAL_STATUSES = (
    "pending",
    "confirmed",
    "checked_out",
)


class AvailabilityServiceError(Exception):

    def __init__(
        self,
        status_code,
        error_code,
        message,
    ):

        super().__init__(message)

        self.status_code = status_code
        self.error_code = error_code
        self.message = message


def utc_now():

    return datetime.now(
        timezone.utc
    ).replace(tzinfo=None)


def to_utc_naive(value: datetime):

    if (
        value.tzinfo is None
        or value.utcoffset() is None
    ):
        raise AvailabilityServiceError(
            422,
            "timezone_required",
            "租借時間必須包含時區",
        )

    return value.astimezone(
        timezone.utc
    ).replace(tzinfo=None)


def validate_rental_period(
    start_at: datetime,
    end_at: datetime,
    now: datetime,
):

    if start_at >= end_at:

        raise AvailabilityServiceError(
            422,
            "invalid_rental_period",
            "租借結束時間必須晚於開始時間",
        )

    if start_at < now:

        raise AvailabilityServiceError(
            422,
            "rental_start_in_past",
            "租借開始時間不能早於現在",
        )

    if any(value.second or value.microsecond for value in (start_at, end_at)):
        raise AvailabilityServiceError(
            422, "rental_hour_required", "租借起訖時間須精確到分鐘",
        )

    if end_at - start_at < timedelta(hours=1):
        raise AvailabilityServiceError(
            422, "invalid_rental_period", "最少租借 1 小時",
        )


def calculate_rental_price(daily_rate, start_at, end_at, quantity=1):
    """Price one physical unit, round half up to TWD, then multiply by quantity."""
    duration = end_at - start_at
    hours = duration.days * 24 + (duration.seconds + 3599) // 3600
    unit_amount = (daily_rate * hours + 12) // 24
    total = unit_amount * quantity
    if total > 2**63 - 1:
        raise AvailabilityServiceError(
            422, "booking_amount_too_large", "訂單總金額超過系統允許範圍",
        )
    return hours, (hours + 23) // 24, unit_amount, total


def get_listed_equipment(
    db: Session,
    equipment_id: int,
):

    equipment = db.scalar(
        select(Equipment).where(
            Equipment.equipment_id == equipment_id,
            Equipment.is_listed.is_(True),
        )
    )

    if equipment is None:

        raise AvailabilityServiceError(
            404,
            "equipment_not_found",
            "找不到上架的器材",
        )

    return equipment


def get_blocked_unit_ids(
    db: Session,
    equipment_id: int,
    start_at: datetime,
    end_at: datetime,
    now: datetime,
):

    # 等待付款的訂單只有在付款期限內
    # 才會繼續占用器材。
    # 若付款期限為 NULL，保守地保留占用。

    # 只有確認可以安全逾期的訂單，
    # 才允許解除原本的器材占用。

    active_booking = and_(
        Booking.status.in_(
            OCCUPYING_BOOKING_STATUSES
        ),
        ~safely_expirable_booking_condition(now),
    )

    # 一般預約時段重疊

    overlapping_period = and_(
        Rental.start_at < end_at,
        Rental.end_at > start_at,
    )

    active_reservation = and_(
        active_booking,
        Rental.status.in_(
            OCCUPYING_RENTAL_STATUSES
        ),
        overlapping_period,
    )

    # 已借出但逾期未歸還的器材，
    # 不允許再被分配給新的預約。

    overdue_rental = and_(
        Rental.status == "checked_out",
        Rental.end_at <= now,
    )

    # 已借出的器材即使訂單狀態異常，
    # 仍然必須保留實際借出的占用。

    checked_out_overlap = and_(
        Rental.status == "checked_out",
        overlapping_period,
    )

    query = (
        select(Rental.unit_id)
        .join(
            Booking,
            Rental.booking_id == Booking.booking_id,
        )
        .join(
            EquipmentUnit,
            Rental.unit_id == EquipmentUnit.unit_id,
        )
        .where(
            EquipmentUnit.equipment_id == equipment_id,
            or_(
                active_reservation,
                overdue_rental,
                checked_out_overlap,
            ),
        )
        .distinct()
    )

    return set(db.scalars(query).all())


def get_available_units(
    db: Session,
    equipment_id: int,
    start_at: datetime,
    end_at: datetime,
    now: datetime,
):

    blocked_unit_ids = get_blocked_unit_ids(
        db,
        equipment_id,
        start_at,
        end_at,
        now,
    )

    query = (
        select(EquipmentUnit)
        .where(
            EquipmentUnit.equipment_id == equipment_id,
            EquipmentUnit.unit_status == "available",
        )
        .order_by(EquipmentUnit.unit_id)
    )

    units = db.scalars(query).all()

    available_units = []

    for unit in units:

        if unit.unit_id not in blocked_unit_ids:

            available_units.append(unit)

    return available_units


def check_availability(
    db: Session,
    equipment_id: int,
    start_at: datetime,
    end_at: datetime,
    quantity: int = 1,
):

    now = utc_now()

    start_at = to_utc_naive(start_at)
    end_at = to_utc_naive(end_at)

    validate_rental_period(
        start_at,
        end_at,
        now,
    )

    if (
        not isinstance(quantity, int)
        or isinstance(quantity, bool)
        or quantity < 1
        or quantity > 1000
    ):

        raise AvailabilityServiceError(
            422,
            "invalid_quantity",
            "租借數量必須介於 1 至 1000",
        )

    equipment = get_listed_equipment(
        db,
        equipment_id,
    )

    all_units = db.scalars(
        select(EquipmentUnit).where(
            EquipmentUnit.equipment_id == equipment_id
        )
    ).all()

    available_units = get_available_units(
        db,
        equipment_id,
        start_at,
        end_at,
        now,
    )

    total_units = len(all_units)

    available_quantity = len(available_units)

    rental_hours, rental_days, unit_amount, estimated_total_amount = (
        calculate_rental_price(equipment.daily_rate, start_at, end_at, quantity)
    )

    return {
        "equipment_id": equipment_id,

        "start_at": start_at.replace(
            tzinfo=timezone.utc
        ),

        "end_at": end_at.replace(
            tzinfo=timezone.utc
        ),

        "total_units": total_units,

        "available_quantity": available_quantity,

        "requested_quantity": quantity,

        "can_rent": available_quantity >= quantity,

        "rental_days": rental_days,
        "rental_hours": rental_hours,
        "estimated_unit_amount": unit_amount,

        "daily_rate": equipment.daily_rate,

        "estimated_total_amount": (
            estimated_total_amount
        ),
    }
