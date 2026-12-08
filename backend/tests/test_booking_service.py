
from datetime import datetime, timedelta, timezone

import pytest

from pydantic import ValidationError
from sqlalchemy import select, func
from sqlalchemy.orm import Session

from app.database import Base, make_engine

from app.auth.schemas import (
    AuthenticatedUser,
    UserRole,
)

from app.models import (
    Booking,
    Equipment,
    EquipmentUnit,
    Rental,
    RentalEvent,
    User,
)

from app.schemas.booking import BookingCreate

from app.services import availability_service

from app.services.rental_service import (
    BookingServiceError,
    create_booking,
)


NOW = datetime(2030, 1, 1, 0, 0)

START = "2030-01-10T10:00:00+08:00"

END = "2030-01-12T10:00:00+08:00"


@pytest.fixture
def engine(tmp_path, monkeypatch):

    test_engine = make_engine(
        f"sqlite:///{tmp_path / 'booking_test.db'}"
    )

    Base.metadata.create_all(test_engine)

    monkeypatch.setattr(
        availability_service,
        "utc_now",
        lambda: NOW,
    )

    with Session(test_engine) as db:

        db.add_all([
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
                name="Lens A",
                category="Lens",
                daily_rate=400,
                description="Test lens",
                is_listed=True,
            ),
            Equipment(
                equipment_id=3,
                name="Hidden Camera",
                category="Camera",
                daily_rate=800,
                description="Hidden equipment",
                is_listed=False,
            ),
        ])

        db.commit()

    yield test_engine

    test_engine.dispose()


def make_identity(
    number=1,
    role=UserRole.CUSTOMER,
    is_active=True,
):

    return AuthenticatedUser(
        external_user_id=f"external-user-{number}",
        username=f"customer-{number}",
        role=role,
        is_active=is_active,
    )


def add_unit(
    engine,
    asset_tag="CAM-001",
    equipment_id=1,
    status="available",
):

    with Session(engine) as db:

        unit = EquipmentUnit(
            equipment_id=equipment_id,
            asset_tag=asset_tag,
            unit_status=status,
        )

        db.add(unit)
        db.commit()
        db.refresh(unit)

        return unit.unit_id


def make_item(
    equipment_id=1,
    quantity=1,
    start_at=START,
    end_at=END,
):

    return {
        "equipment_id": equipment_id,
        "quantity": quantity,
        "start_at": start_at,
        "end_at": end_at,
    }


def make_booking_data(
    equipment_id=1,
    quantity=1,
    start_at=START,
    end_at=END,
):

    return BookingCreate(
        items=[
            make_item(
                equipment_id,
                quantity,
                start_at,
                end_at,
            )
        ]
    )


def submit_booking(
    engine,
    booking_data=None,
    identity=None,
):

    if booking_data is None:

        booking_data = make_booking_data()

    if identity is None:

        identity = make_identity()

    with Session(engine) as db:

        return create_booking(
            db,
            identity,
            booking_data,
        )


def count_records(engine, model):

    with Session(engine) as db:

        return db.scalar(
            select(func.count()).select_from(model)
        )


def get_rentals(engine, booking_id):

    with Session(engine) as db:

        return db.scalars(
            select(Rental)
            .where(Rental.booking_id == booking_id)
            .order_by(Rental.rental_id)
        ).all()


# 訂單建立測試


def test_create_booking(engine):

    add_unit(engine)

    result = submit_booking(engine)

    assert result.booking_id > 0
    assert result.booking_number.startswith("BK-")
    assert result.status == "pending_payment"
    assert result.total_amount == 1200

    assert len(result.rentals) == 1

    assert count_records(engine, Booking) == 1
    assert count_records(engine, Rental) == 1


def test_create_multiple_units(engine):

    add_unit(engine, "CAM-001")
    add_unit(engine, "CAM-002")
    add_unit(engine, "CAM-003")

    result = submit_booking(
        engine,
        make_booking_data(quantity=2),
    )

    assert len(result.rentals) == 2

    assert result.total_amount == 2400

    assert count_records(engine, Rental) == 2


def test_create_multiple_equipment_types(engine):

    add_unit(engine, "CAM-001", 1)
    add_unit(engine, "CAM-002", 1)
    add_unit(engine, "LEN-001", 2)

    data = BookingCreate(
        items=[
            make_item(1, 2),
            make_item(2, 1),
        ]
    )

    result = submit_booking(engine, data)

    assert len(result.rentals) == 3
    assert result.total_amount == 3200


def test_booking_number_is_unique(engine):

    add_unit(engine, "CAM-001")
    add_unit(engine, "CAM-002")

    first = submit_booking(engine)

    second = submit_booking(engine)

    assert first.booking_number != second.booking_number


def test_rental_initial_status(engine):

    add_unit(engine)

    result = submit_booking(engine)

    assert result.rentals[0].status == "pending"


def test_unit_status_remains_available(engine):

    unit_id = add_unit(engine)

    submit_booking(engine)

    with Session(engine) as db:

        unit = db.get(EquipmentUnit, unit_id)

        assert unit.unit_status == "available"


# 自動分配測試


def test_allocate_lowest_unit_id(engine):

    first_id = add_unit(engine, "CAM-001")

    add_unit(engine, "CAM-002")

    result = submit_booking(engine)

    rentals = get_rentals(
        engine,
        result.booking_id,
    )

    assert rentals[0].unit_id == first_id


def test_allocate_distinct_units(engine):

    add_unit(engine, "CAM-001")
    add_unit(engine, "CAM-002")

    result = submit_booking(
        engine,
        make_booking_data(quantity=2),
    )

    rentals = get_rentals(
        engine,
        result.booking_id,
    )

    unit_ids = [
        rental.unit_id for rental in rentals
    ]

    assert len(set(unit_ids)) == 2


@pytest.mark.parametrize(
    "status",
    ["maintenance", "retired"],
)
def test_unavailable_unit_not_allocated(
    engine,
    status,
):

    add_unit(
        engine,
        "CAM-001",
        status=status,
    )

    available_id = add_unit(
        engine,
        "CAM-002",
    )

    result = submit_booking(engine)

    rentals = get_rentals(
        engine,
        result.booking_id,
    )

    assert rentals[0].unit_id == available_id


def test_no_inventory(engine):

    with pytest.raises(BookingServiceError) as exc:

        submit_booking(engine)

    assert exc.value.status_code == 409

    assert exc.value.error_code == (
        "insufficient_inventory"
    )


def test_insufficient_quantity(engine):

    add_unit(engine)

    with pytest.raises(BookingServiceError) as exc:

        submit_booking(
            engine,
            make_booking_data(quantity=2),
        )

    assert exc.value.status_code == 409


@pytest.mark.parametrize(
    "equipment_id",
    [3, 999],
)
def test_missing_or_hidden_equipment(
    engine,
    equipment_id,
):

    with pytest.raises(BookingServiceError) as exc:

        submit_booking(
            engine,
            make_booking_data(
                equipment_id=equipment_id
            ),
        )

    assert exc.value.status_code == 404

    assert exc.value.error_code == (
        "equipment_not_found"
    )


# 時段衝突測試


def test_overlapping_booking_rejected(engine):

    add_unit(engine)

    submit_booking(engine)

    with pytest.raises(BookingServiceError) as exc:

        submit_booking(
            engine,
            identity=make_identity(2),
        )

    assert exc.value.status_code == 409

    assert count_records(engine, Booking) == 1


def test_allocate_another_available_unit(engine):

    first_id = add_unit(engine, "CAM-001")
    second_id = add_unit(engine, "CAM-002")

    first = submit_booking(engine)

    second = submit_booking(
        engine,
        identity=make_identity(2),
    )

    first_rentals = get_rentals(
        engine,
        first.booking_id,
    )

    second_rentals = get_rentals(
        engine,
        second.booking_id,
    )

    assert first_rentals[0].unit_id == first_id

    assert second_rentals[0].unit_id == second_id


def test_adjacent_booking_allowed(engine):

    add_unit(engine)

    submit_booking(engine)

    second = submit_booking(
        engine,
        make_booking_data(
            start_at=END,
            end_at="2030-01-14T10:00:00+08:00",
        ),
    )

    assert second.booking_id > 0

    assert count_records(engine, Booking) == 2


def test_non_overlapping_booking_allowed(engine):

    add_unit(engine)

    submit_booking(engine)

    second = submit_booking(
        engine,
        make_booking_data(
            start_at="2030-01-15T10:00:00+08:00",
            end_at="2030-01-17T10:00:00+08:00",
        ),
    )

    assert second.booking_id > 0


def test_past_start_time_rejected(engine):

    add_unit(engine)

    data = make_booking_data(
        start_at="2029-12-30T10:00:00Z",
        end_at="2030-01-02T10:00:00Z",
    )

    with pytest.raises(BookingServiceError) as exc:

        submit_booking(engine, data)

    assert exc.value.error_code == (
        "rental_start_in_past"
    )


# 金額計算測試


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
    engine,
    hours,
    expected_days,
):

    add_unit(engine)

    start_at = datetime.fromisoformat(START)

    end_at = start_at + timedelta(hours=hours)

    result = submit_booking(
        engine,
        make_booking_data(
            start_at=start_at.isoformat(),
            end_at=end_at.isoformat(),
        ),
    )

    assert result.rentals[0].rental_days == (
        expected_days
    )

    assert result.rentals[0].rental_hours == hours
    assert result.total_amount == (
        hours * 25
    )


def test_daily_rate_snapshot(engine):

    add_unit(engine)

    result = submit_booking(engine)

    with Session(engine) as db:

        equipment = db.get(Equipment, 1)

        equipment.daily_rate = 1000

        db.commit()

    rentals = get_rentals(
        engine,
        result.booking_id,
    )

    assert rentals[0].daily_rate_at_booking == 600

    assert rentals[0].rental_amount == 1200


def test_total_amount_matches_rentals(engine):

    add_unit(engine, "CAM-001", 1)
    add_unit(engine, "LEN-001", 2)

    result = submit_booking(
        engine,
        BookingCreate(
            items=[
                make_item(1),
                make_item(2),
            ]
        ),
    )

    total = sum(
        rental.rental_amount
        for rental in result.rentals
    )

    assert result.total_amount == total


# 付款期限測試


def test_payment_deadline(engine):

    add_unit(engine)

    result = submit_booking(engine)

    expected_deadline = (
        NOW + timedelta(minutes=15)
    ).replace(tzinfo=timezone.utc)

    assert result.payment_deadline_at == (
        expected_deadline
    )


def test_pending_payment_blocks_unit(engine):

    add_unit(engine)

    submit_booking(engine)

    with pytest.raises(BookingServiceError) as exc:

        submit_booking(engine)

    assert exc.value.error_code == (
        "insufficient_inventory"
    )


def test_expired_booking_releases_unit(
    engine,
    monkeypatch,
):

    unit_id = add_unit(engine)

    first = submit_booking(engine)

    monkeypatch.setattr(
        availability_service,
        "utc_now",
        lambda: NOW + timedelta(minutes=16),
    )

    second = submit_booking(
        engine,
        identity=make_identity(2),
    )

    with Session(engine) as db:

        expired = db.get(
            Booking,
            first.booking_id,
        )

        assert expired.status == "expired"

        old_rental = db.scalar(
            select(Rental).where(
                Rental.booking_id == first.booking_id
            )
        )

        assert old_rental.status == "canceled"

        event = db.scalar(
            select(RentalEvent).where(
                RentalEvent.rental_id
                == old_rental.rental_id
            )
        )

        assert event is not None
        assert event.event_type == "canceled"

    rentals = get_rentals(
        engine,
        second.booking_id,
    )

    assert rentals[0].unit_id == unit_id


def test_exact_payment_deadline_releases_unit(
    engine,
    monkeypatch,
):

    add_unit(engine)

    first = submit_booking(engine)

    monkeypatch.setattr(
        availability_service,
        "utc_now",
        lambda: NOW + timedelta(minutes=15),
    )

    submit_booking(engine)

    with Session(engine) as db:

        booking = db.get(
            Booking,
            first.booking_id,
        )

        assert booking.status == "expired"


def test_payment_verifying_not_expired(
    engine,
    monkeypatch,
):

    add_unit(engine)

    first = submit_booking(engine)

    with Session(engine) as db:

        booking = db.get(
            Booking,
            first.booking_id,
        )

        booking.status = "payment_verifying"

        db.commit()

    monkeypatch.setattr(
        availability_service,
        "utc_now",
        lambda: NOW + timedelta(minutes=30),
    )

    with pytest.raises(BookingServiceError) as exc:

        submit_booking(engine)

    assert exc.value.status_code == 409

    with Session(engine) as db:

        booking = db.get(
            Booking,
            first.booking_id,
        )

        assert booking.status == "payment_verifying"


# 交易完整性測試


def test_failed_booking_creates_no_records(engine):

    add_unit(engine)

    with pytest.raises(BookingServiceError):

        submit_booking(
            engine,
            make_booking_data(quantity=2),
        )

    assert count_records(engine, Booking) == 0
    assert count_records(engine, Rental) == 0
    assert count_records(engine, User) == 0


def test_multi_item_booking_is_atomic(engine):

    add_unit(engine, "CAM-001", 1)

    data = BookingCreate(
        items=[
            make_item(1),
            make_item(2),
        ]
    )

    with pytest.raises(BookingServiceError):

        submit_booking(engine, data)

    assert count_records(engine, Booking) == 0
    assert count_records(engine, Rental) == 0
    assert count_records(engine, User) == 0


def test_failed_booking_preserves_existing_booking(
    engine,
):

    add_unit(engine)

    first = submit_booking(engine)

    with pytest.raises(BookingServiceError):

        submit_booking(
            engine,
            identity=make_identity(2),
        )

    assert count_records(engine, Booking) == 1
    assert count_records(engine, Rental) == 1
    assert count_records(engine, User) == 1

    with Session(engine) as db:

        booking = db.get(
            Booking,
            first.booking_id,
        )

        assert booking.status == "pending_payment"


def test_expiration_rolled_back_on_failed_booking(
    engine,
    monkeypatch,
):

    add_unit(engine)

    first = submit_booking(engine)

    monkeypatch.setattr(
        availability_service,
        "utc_now",
        lambda: NOW + timedelta(minutes=16),
    )

    with pytest.raises(BookingServiceError):

        submit_booking(
            engine,
            make_booking_data(quantity=2),
        )

    with Session(engine) as db:

        booking = db.get(
            Booking,
            first.booking_id,
        )

        assert booking.status == "pending_payment"

        rental = db.scalar(
            select(Rental).where(
                Rental.booking_id == first.booking_id
            )
        )

        assert rental.status == "pending"

    assert count_records(engine, RentalEvent) == 0


# 身分驗證測試


def test_external_user_mapping(engine):

    add_unit(engine)

    result = submit_booking(engine)

    with Session(engine) as db:

        booking = db.get(
            Booking,
            result.booking_id,
        )

        user = db.get(
            User,
            booking.user_id,
        )

        assert user.external_user_id == (
            "external-user-1"
        )

        assert user.password_hash is None


def test_existing_user_reused(engine):

    add_unit(engine, "CAM-001")
    add_unit(engine, "CAM-002")

    submit_booking(engine)
    submit_booking(engine)

    assert count_records(engine, User) == 1
    assert count_records(engine, Booking) == 2


@pytest.mark.parametrize(
    "role",
    [UserRole.ADMIN, UserRole.OWNER],
)
def test_non_customer_cannot_create_booking(
    engine,
    role,
):

    add_unit(engine)

    with pytest.raises(BookingServiceError) as exc:

        submit_booking(
            engine,
            identity=make_identity(role=role),
        )

    assert exc.value.status_code == 403

    assert count_records(engine, Booking) == 0


def test_inactive_user_rejected(engine):

    add_unit(engine)

    with pytest.raises(BookingServiceError) as exc:

        submit_booking(
            engine,
            identity=make_identity(
                is_active=False
            ),
        )

    assert exc.value.error_code == (
        "account_inactive"
    )


def test_username_conflict(engine):

    add_unit(engine, "CAM-001")
    add_unit(engine, "CAM-002")

    submit_booking(engine)

    conflicting_identity = AuthenticatedUser(
        external_user_id="different-external-id",
        username="customer-1",
        role=UserRole.CUSTOMER,
        is_active=True,
    )

    with pytest.raises(BookingServiceError) as exc:

        submit_booking(
            engine,
            identity=conflicting_identity,
        )

    assert exc.value.error_code == (
        "user_identity_conflict"
    )

    assert count_records(engine, Booking) == 1


# 時區測試


def test_timezone_conversion(engine):

    add_unit(engine)

    result = submit_booking(engine)

    expected_start = datetime(
        2030, 1, 10, 2, 0,
        tzinfo=timezone.utc,
    )

    expected_end = datetime(
        2030, 1, 12, 2, 0,
        tzinfo=timezone.utc,
    )

    assert result.rentals[0].start_at == (
        expected_start
    )

    assert result.rentals[0].end_at == (
        expected_end
    )

    rentals = get_rentals(
        engine,
        result.booking_id,
    )

    assert rentals[0].start_at == (
        expected_start.replace(tzinfo=None)
    )


# Schema 資料驗證測試


def test_empty_booking_rejected():

    with pytest.raises(ValidationError):

        BookingCreate(items=[])


@pytest.mark.parametrize(
    "quantity",
    [0, -1, 1001, True, 1.5, "2"],
)
def test_invalid_quantity_rejected(quantity):

    with pytest.raises(ValidationError):

        make_booking_data(quantity=quantity)


@pytest.mark.parametrize(
    "equipment_id",
    [0, -1, True, "1", 2**63],
)
def test_invalid_equipment_id_rejected(
    equipment_id,
):

    with pytest.raises(ValidationError):

        make_booking_data(
            equipment_id=equipment_id
        )


def test_duplicate_equipment_rejected():

    with pytest.raises(ValidationError):

        BookingCreate(
            items=[
                make_item(1),
                make_item(1),
            ]
        )


def test_total_quantity_limit():

    with pytest.raises(ValidationError):

        BookingCreate(
            items=[
                make_item(1, 600),
                make_item(2, 401),
            ]
        )


def test_too_many_items_rejected():

    with pytest.raises(ValidationError):

        BookingCreate(
            items=[
                make_item(i)
                for i in range(1, 52)
            ]
        )


def test_missing_timezone_rejected():

    with pytest.raises(ValidationError):

        make_booking_data(
            start_at="2030-01-10T10:00:00",
            end_at="2030-01-12T10:00:00",
        )


def test_reversed_time_range_rejected():

    with pytest.raises(ValidationError):

        make_booking_data(
            start_at=END,
            end_at=START,
        )


def test_equal_time_range_rejected():

    with pytest.raises(ValidationError):

        make_booking_data(
            start_at=START,
            end_at=START,
        )


@pytest.mark.parametrize(
    "field,value",
    [
        ("user_id", 999),
        ("total_amount", 0),
        ("status", "confirmed"),
        ("payment_deadline_at", END),
        ("booking_number", "FAKE-BOOKING"),
    ],
)
def test_protected_booking_fields_rejected(
    field,
    value,
):

    data = {
        "items": [make_item()],
        field: value,
    }

    with pytest.raises(ValidationError):

        BookingCreate(**data)


@pytest.mark.parametrize(
    "field,value",
    [
        ("unit_id", 999),
        ("daily_rate_at_booking", 0),
        ("rental_amount", 0),
        ("status", "confirmed"),
    ],
)
def test_protected_rental_fields_rejected(
    field,
    value,
):

    item = make_item()

    item[field] = value

    with pytest.raises(ValidationError):

        BookingCreate(items=[item])


@pytest.mark.parametrize("rate,hours,unit_amount", [
    (0, 1, 0), (1, 1, 0), (12, 1, 1), (1000, 1, 42),
    (1000, 3, 125), (1000, 25, 1042), (1000, 49, 2042),
])
def test_hourly_quote_matches_booking_and_storage(engine, rate, hours, unit_amount):
    add_unit(engine, "CAM-001")
    add_unit(engine, "CAM-002")
    start_at = datetime.fromisoformat(START)
    end_at = start_at + timedelta(hours=hours)
    with Session(engine) as db:
        db.get(Equipment, 1).daily_rate = rate
        db.commit()
        quote = availability_service.check_availability(db, 1, start_at, end_at, 2)
    result = submit_booking(engine, make_booking_data(
        quantity=2, start_at=start_at.isoformat(), end_at=end_at.isoformat(),
    ))
    assert quote["rental_hours"] == hours
    assert quote["estimated_unit_amount"] == unit_amount
    assert quote["estimated_total_amount"] == result.total_amount == unit_amount * 2
    assert all(r.rental_hours == hours and r.rental_amount == unit_amount for r in result.rentals)
    stored = get_rentals(engine, result.booking_id)
    assert all(r.rental_hours == hours and r.rental_amount == unit_amount for r in stored)


@pytest.mark.parametrize("start,end", [
    ("2030-01-10T10:01:00+08:00", "2030-01-10T12:00:00+08:00"),
    ("2030-01-10T10:00:00+08:00", "2030-01-10T11:00:01+08:00"),
    ("2030-01-10T10:00:00.000001+08:00", "2030-01-10T11:00:00+08:00"),
    ("2030-01-10T10:00:00+05:30", "2030-01-10T11:00:00+05:30"),
])
def test_hourly_rejects_non_whole_taiwan_endpoints(engine, start, end):
    add_unit(engine)
    with Session(engine) as db, pytest.raises(availability_service.AvailabilityServiceError) as error:
        availability_service.check_availability(db, 1, datetime.fromisoformat(start), datetime.fromisoformat(end))
    assert error.value.error_code == "rental_hour_required"
    with pytest.raises(BookingServiceError) as error:
        submit_booking(engine, make_booking_data(start_at=start, end_at=end))
    assert error.value.error_code == "rental_hour_required"
    assert count_records(engine, Booking) == count_records(engine, Rental) == 0


def test_hourly_quote_and_booking_reject_integer_overflow(engine):
    add_unit(engine)
    add_unit(engine, "CAM-002")
    with Session(engine) as db:
        db.get(Equipment, 1).daily_rate = 2**63 - 1
        db.commit()
        with pytest.raises(availability_service.AvailabilityServiceError) as error:
            availability_service.check_availability(
                db, 1, datetime.fromisoformat(START), datetime.fromisoformat(END), 2,
            )
    assert error.value.error_code == "booking_amount_too_large"
    with pytest.raises(BookingServiceError) as error:
        submit_booking(engine, make_booking_data(quantity=2))
    assert error.value.error_code == "booking_amount_too_large"
    assert count_records(engine, Booking) == 0
