
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy.orm import Session

from app.database import Base, make_engine
from app.models import (
    Booking,
    Equipment,
    EquipmentUnit,
    Rental,
    Role,
    User,
)

from app.services import availability_service
from app.services.availability_service import (
    AvailabilityServiceError,
    check_availability,
)


NOW = datetime(2030, 1, 1, 0, 0)

START = datetime(2030, 1, 10, 10, 0)
END = datetime(2030, 1, 12, 10, 0)


@pytest.fixture
def db(tmp_path, monkeypatch):

    engine = make_engine(
        f"sqlite:///{tmp_path / 'availability.db'}"
    )

    Base.metadata.create_all(engine)

    monkeypatch.setattr(
        availability_service,
        "utc_now",
        lambda: NOW,
    )

    with Session(engine) as session:

        session.add_all([
            Equipment(
                equipment_id=1,
                name="Camera A",
                category="Camera",
                daily_rate=600,
                description="Test camera",
                is_listed=True,
            ),
            Equipment(
                equipment_id=2,
                name="Hidden Camera",
                category="Camera",
                daily_rate=800,
                description="Unlisted camera",
                is_listed=False,
            ),
        ])

        role = Role(name="Customer")

        session.add(role)
        session.flush()

        user = User(
            id=1,
            username="availability_test_user",
            password_hash=None,
            role_id=role.id,
            is_active=True,
        )

        session.add(user)
        session.commit()

        yield session

    engine.dispose()


def add_unit(
    db,
    asset_tag="CAM-001",
    status="available",
    equipment_id=1,
):

    unit = EquipmentUnit(
        equipment_id=equipment_id,
        asset_tag=asset_tag,
        unit_status=status,
    )

    db.add(unit)
    db.commit()
    db.refresh(unit)

    return unit.unit_id


def add_rental(
    db,
    unit_id,
    start_at=START,
    end_at=END,
    booking_status="confirmed",
    rental_status="confirmed",
    payment_deadline_at=None,
):

    from uuid import uuid4

    booking = Booking(
        booking_number=f"TEST-{uuid4().hex}",
        user_id=1,
        total_amount=1200,
        status=booking_status,
        payment_deadline_at=payment_deadline_at,
    )

    db.add(booking)
    db.flush()

    rental = Rental(
        booking_id=booking.booking_id,
        unit_id=unit_id,
        daily_rate_at_booking=600,
        start_at=start_at,
        end_at=end_at,
        rental_days=2,
        rental_amount=1200,
        status=rental_status,
    )

    db.add(rental)
    db.commit()

    return booking.booking_id


def query_availability(
    db,
    start_at=START,
    end_at=END,
    quantity=1,
    equipment_id=1,
):

    return check_availability(
        db,
        equipment_id,
        start_at.replace(tzinfo=timezone.utc),
        end_at.replace(tzinfo=timezone.utc),
        quantity,
    )


def test_no_inventory(db):

    result = query_availability(db)

    assert result["total_units"] == 0
    assert result["available_quantity"] == 0
    assert result["can_rent"] is False


def test_available_unit(db):

    add_unit(db)

    result = query_availability(db)

    assert result["available_quantity"] == 1
    assert result["can_rent"] is True


def test_multiple_available_units(db):

    add_unit(db, "CAM-001")
    add_unit(db, "CAM-002")
    add_unit(db, "CAM-003")

    result = query_availability(
        db,
        quantity=3,
    )

    assert result["total_units"] == 3
    assert result["available_quantity"] == 3
    assert result["can_rent"] is True


def test_insufficient_quantity(db):

    add_unit(db)

    result = query_availability(
        db,
        quantity=2,
    )

    assert result["available_quantity"] == 1
    assert result["can_rent"] is False


@pytest.mark.parametrize(
    "status",
    ["maintenance", "retired"],
)
def test_unavailable_unit_status(db, status):

    add_unit(db, status=status)

    result = query_availability(db)

    assert result["total_units"] == 1
    assert result["available_quantity"] == 0


def test_mixed_inventory(db):

    add_unit(db, "CAM-001", "available")
    add_unit(db, "CAM-002", "maintenance")
    add_unit(db, "CAM-003", "retired")

    result = query_availability(db)

    assert result["total_units"] == 3
    assert result["available_quantity"] == 1


@pytest.mark.parametrize(
    "existing_start,existing_end",
    [
        (
            START - timedelta(days=1),
            START + timedelta(hours=1),
        ),
        (
            END - timedelta(hours=1),
            END + timedelta(days=1),
        ),
        (START, END),
        (
            START + timedelta(hours=1),
            END - timedelta(hours=1),
        ),
        (
            START - timedelta(days=1),
            END + timedelta(days=1),
        ),
    ],
)
def test_overlapping_period(
    db,
    existing_start,
    existing_end,
):

    unit_id = add_unit(db)

    add_rental(
        db,
        unit_id,
        existing_start,
        existing_end,
    )

    result = query_availability(db)

    assert result["available_quantity"] == 0
    assert result["can_rent"] is False


@pytest.mark.parametrize(
    "existing_start,existing_end",
    [
        (
            START - timedelta(days=2),
            START,
        ),
        (
            END,
            END + timedelta(days=2),
        ),
        (
            START - timedelta(days=3),
            START - timedelta(days=1),
        ),
        (
            END + timedelta(days=1),
            END + timedelta(days=3),
        ),
    ],
)
def test_non_overlapping_period(
    db,
    existing_start,
    existing_end,
):

    unit_id = add_unit(db)

    add_rental(
        db,
        unit_id,
        existing_start,
        existing_end,
    )

    result = query_availability(db)

    assert result["available_quantity"] == 1


@pytest.mark.parametrize(
    "booking_status",
    [
        "payment_verifying",
        "confirmed",
        "cancel_requested",
        "cancel_rejected",
        "refunding",
    ],
)
def test_active_booking_blocks_unit(
    db,
    booking_status,
):

    unit_id = add_unit(db)

    add_rental(
        db,
        unit_id,
        booking_status=booking_status,
    )

    result = query_availability(db)

    assert result["available_quantity"] == 0


def test_pending_payment_before_deadline(db):

    unit_id = add_unit(db)

    add_rental(
        db,
        unit_id,
        booking_status="pending_payment",
        rental_status="pending",
        payment_deadline_at=NOW + timedelta(minutes=15),
    )

    result = query_availability(db)

    assert result["available_quantity"] == 0


def test_pending_payment_after_deadline(db):

    unit_id = add_unit(db)

    booking_id = add_rental(
        db,
        unit_id,
        booking_status="pending_payment",
        rental_status="pending",
        payment_deadline_at=NOW - timedelta(minutes=1),
    )

    result = query_availability(db)

    assert result["available_quantity"] == 1

    # GET 查詢不能直接修改訂單狀態
    booking = db.get(Booking, booking_id)

    assert booking.status == "pending_payment"


def test_pending_payment_at_deadline(db):

    unit_id = add_unit(db)

    add_rental(
        db,
        unit_id,
        booking_status="pending_payment",
        rental_status="pending",
        payment_deadline_at=NOW,
    )

    result = query_availability(db)

    assert result["available_quantity"] == 1


def test_pending_payment_without_deadline(db):

    unit_id = add_unit(db)

    add_rental(
        db,
        unit_id,
        booking_status="pending_payment",
        rental_status="pending",
    )

    result = query_availability(db)

    assert result["available_quantity"] == 0


@pytest.mark.parametrize(
    "booking_status",
    ["canceled", "expired", "completed"],
)
def test_inactive_booking_does_not_block(
    db,
    booking_status,
):

    unit_id = add_unit(db)

    add_rental(
        db,
        unit_id,
        booking_status=booking_status,
    )

    result = query_availability(db)

    assert result["available_quantity"] == 1


@pytest.mark.parametrize(
    "rental_status",
    ["returned", "canceled"],
)
def test_finished_rental_does_not_block(
    db,
    rental_status,
):

    unit_id = add_unit(db)

    add_rental(
        db,
        unit_id,
        rental_status=rental_status,
    )

    result = query_availability(db)

    assert result["available_quantity"] == 1


def test_overdue_checked_out_unit(db):

    unit_id = add_unit(db)

    add_rental(
        db,
        unit_id,
        start_at=NOW - timedelta(days=3),
        end_at=NOW - timedelta(days=1),
        rental_status="checked_out",
    )

    result = query_availability(db)

    assert result["available_quantity"] == 0


def test_checked_out_at_return_deadline(db):

    unit_id = add_unit(db)

    add_rental(
        db,
        unit_id,
        start_at=NOW - timedelta(days=2),
        end_at=NOW,
        rental_status="checked_out",
    )

    result = query_availability(db)

    assert result["available_quantity"] == 0


def test_checked_out_with_abnormal_booking(db):

    unit_id = add_unit(db)

    add_rental(
        db,
        unit_id,
        booking_status="canceled",
        rental_status="checked_out",
    )

    result = query_availability(db)

    assert result["available_quantity"] == 0


def test_checked_out_before_future_period(db):

    unit_id = add_unit(db)

    add_rental(
        db,
        unit_id,
        start_at=NOW - timedelta(hours=1),
        end_at=NOW + timedelta(days=1),
        rental_status="checked_out",
    )

    result = query_availability(db)

    assert result["available_quantity"] == 1


def test_other_equipment_not_counted(db):

    add_unit(db, "CAM-001", equipment_id=1)
    add_unit(db, "CAM-002", equipment_id=2)

    result = query_availability(db)

    assert result["total_units"] == 1
    assert result["available_quantity"] == 1


@pytest.mark.parametrize(
    "equipment_id",
    [2, 999],
)
def test_missing_or_unlisted_equipment(
    db,
    equipment_id,
):

    with pytest.raises(AvailabilityServiceError) as exc:

        query_availability(
            db,
            equipment_id=equipment_id,
        )

    assert exc.value.status_code == 404


@pytest.mark.parametrize(
    "hours,expected_days",
    [
        (1, 1),
        (23, 1),
        (24, 1),
        (25, 2),
        (48, 2),
        (49, 3),
    ],
)
def test_rental_day_calculation(
    db,
    hours,
    expected_days,
):

    result = query_availability(
        db,
        end_at=START + timedelta(hours=hours),
        quantity=2,
    )

    assert result["rental_days"] == expected_days
    assert result["rental_hours"] == hours
    assert result["estimated_unit_amount"] == hours * 25

    assert result["estimated_total_amount"] == (
        hours * 25 * 2
    )


@pytest.mark.parametrize(
    "quantity",
    [0, -1, 1001, True, 1.5],
)
def test_invalid_quantity(db, quantity):

    with pytest.raises(AvailabilityServiceError) as exc:

        query_availability(
            db,
            quantity=quantity,
        )

    assert exc.value.status_code == 422


@pytest.mark.parametrize(
    "end_at",
    [
        START,
        START - timedelta(days=1),
    ],
)
def test_invalid_time_range(db, end_at):

    with pytest.raises(AvailabilityServiceError) as exc:

        query_availability(
            db,
            end_at=end_at,
        )

    assert exc.value.error_code == "invalid_rental_period"


def test_past_start_time(db):

    with pytest.raises(AvailabilityServiceError) as exc:

        query_availability(
            db,
            start_at=NOW - timedelta(days=1),
        )

    assert exc.value.error_code == "rental_start_in_past"


def test_missing_timezone(db):

    with pytest.raises(AvailabilityServiceError) as exc:

        check_availability(
            db,
            1,
            START,
            END,
        )

    assert exc.value.error_code == "timezone_required"


def test_timezone_conversion(db):

    taiwan_timezone = timezone(
        timedelta(hours=8)
    )

    result = check_availability(
        db,
        1,
        datetime(
            2030, 1, 10, 18, 0,
            tzinfo=taiwan_timezone,
        ),
        datetime(
            2030, 1, 12, 18, 0,
            tzinfo=taiwan_timezone,
        ),
    )

    assert result["start_at"] == START.replace(
        tzinfo=timezone.utc
    )

    assert result["end_at"] == END.replace(
        tzinfo=timezone.utc
    )

    assert result["rental_days"] == 2


def test_multiple_reservations_same_unit(db):

    unit_id = add_unit(db, "CAM-001")

    add_unit(db, "CAM-002")

    add_rental(
        db,
        unit_id,
        START,
        START + timedelta(hours=12),
    )

    add_rental(
        db,
        unit_id,
        START + timedelta(hours=12),
        END,
    )

    result = query_availability(db)

    assert result["total_units"] == 2
    assert result["available_quantity"] == 1
