
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from threading import Barrier

import pytest

from sqlalchemy import event, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth.schemas import AuthenticatedUser, UserRole
from app.database import Base, make_engine

from app.models import (
    Booking,
    Equipment,
    EquipmentUnit,
    Payment,
    Rental,
    RentalEvent,
    Role,
    User,
)

from app.schemas.booking import BookingCreate

from app.services import (
    availability_service,
    rental_service,
)

from app.services.payment_confirmation_service import (
    confirm_booking_payment,
)

from app.services.rental_service import (
    BookingServiceError,
    checkout_booking,
    create_booking,
)

from accounts import account_id, seed_accounts


NOW = datetime(2030, 1, 1, 0, 0)

START = "2030-01-10T10:00:00+08:00"
END = "2030-01-12T10:00:00+08:00"

START_UTC = datetime(2030, 1, 10, 2, 0)
END_UTC = datetime(2030, 1, 12, 2, 0)

AMOUNT = 2400


# 建立獨立測試資料庫

@pytest.fixture
def engine(tmp_path, monkeypatch):

    database_path = tmp_path / "checkout.db"

    engine = make_engine(
        f"sqlite:///{database_path}"
    )

    Base.metadata.create_all(engine)
    seed_accounts(engine, "user-{}")

    monkeypatch.setattr(
        availability_service,
        "utc_now",
        lambda: NOW,
    )

    try:

        with Session(engine) as db:

            db.add(
                Equipment(
                    equipment_id=1,
                    name="Camera A",
                    category="Camera",
                    daily_rate=600,
                    description="Test camera",
                    is_listed=True,
                )
            )

            db.flush()

            for number in range(1, 5):

                db.add(
                    EquipmentUnit(
                        equipment_id=1,
                        asset_tag=f"CAM-{number:03d}",
                        unit_status="available",
                    )
                )

            db.commit()

        yield engine

    finally:

        engine.dispose()


# 建立使用者身分

def make_identity(
    number=1,
    role=UserRole.CUSTOMER,
    permissions=None,
    is_active=True,
):

    return AuthenticatedUser(
        user_id=account_id(number, role),
        username=f"user-{number}",
        role=role,
        is_active=is_active,
        permissions=frozenset(permissions or []),
    )


def make_admin():

    return make_identity(
        number=100,
        role=UserRole.ADMIN,
        permissions=["checkout_rentals"],
    )


def make_owner():

    return make_identity(
        number=200,
        role=UserRole.OWNER,
    )


# 建立租借訂單

def make_booking(
    engine,
    number=1,
    quantity=2,
):

    booking_data = BookingCreate(
        items=[
            {
                "equipment_id": 1,
                "quantity": quantity,
                "start_at": START,
                "end_at": END,
            }
        ]
    )

    with Session(engine) as db:

        return create_booking(
            db,
            make_identity(number),
            booking_data,
        )


# 建立付款紀錄

def add_payment(
    engine,
    booking_id,
    amount=AMOUNT,
    status="pending",
    provider_trade_no=None,
    paid_at=None,
):

    with Session(engine) as db:

        count = db.scalar(
            select(func.count(Payment.payment_id))
        )

        payment = Payment(
            booking_id=booking_id,
            provider="ecpay",
            merchant_trade_no=f"TEST-{count + 1}",
            provider_trade_no=provider_trade_no,
            amount=amount,
            status=status,
            paid_at=paid_at,
            created_at=NOW,
        )

        db.add(payment)

        db.flush()

        payment_id = payment.payment_id

        db.commit()

        return payment_id


# 建立已完成付款的訂單

@pytest.fixture
def prepared(engine, monkeypatch):

    booking = make_booking(engine)

    payment_id = add_payment(
        engine,
        booking.booking_id,
    )

    with Session(engine) as db:

        confirm_booking_payment(
            db,
            booking.booking_id,
            payment_id,
            AMOUNT,
            "CHECKOUT-TRADE-001",
        )

    # 模擬已到達租借開始時間

    monkeypatch.setattr(
        availability_service,
        "utc_now",
        lambda: START_UTC,
    )

    return booking.booking_id, payment_id


# 執行借出

def checkout(
    engine,
    booking_id,
    identity=None,
):

    if identity is None:

        identity = make_admin()

    with Session(engine) as db:

        return checkout_booking(
            db,
            identity,
            booking_id,
        )


# 驗證錯誤代碼

def assert_error(
    engine,
    booking_id,
    expected_code,
    identity=None,
):

    with pytest.raises(BookingServiceError) as error:

        checkout(
            engine,
            booking_id,
            identity,
        )

    assert error.value.error_code == expected_code

    return error.value


# 資料庫完整快照

def snapshot(engine):

    with Session(engine) as db:

        models = (
            Booking,
            Rental,
            Payment,
            RentalEvent,
            EquipmentUnit,
            User,
            Role,
        )

        result = {}

        for model in models:

            columns = list(model.__table__.columns)

            rows = db.execute(
                select(*columns)
                .order_by(columns[0])
            ).all()

            result[model.__tablename__] = [
                tuple(row)
                for row in rows
            ]

        return result


# 修改指定資料

def update_record(
    engine,
    model,
    record_id,
    **values,
):

    with Session(engine) as db:

        record = db.get(
            model,
            record_id,
        )

        for name, value in values.items():

            setattr(record, name, value)

        db.commit()


def get_rental_ids(engine, booking_id):

    with Session(engine) as db:

        return list(
            db.scalars(
                select(Rental.rental_id)
                .where(
                    Rental.booking_id == booking_id
                )
                .order_by(Rental.rental_id)
            ).all()
        )


def get_unit_ids(engine, booking_id):

    with Session(engine) as db:

        return list(
            db.scalars(
                select(Rental.unit_id)
                .where(
                    Rental.booking_id == booking_id
                )
                .order_by(Rental.rental_id)
            ).all()
        )


def count_checkout_events(engine):

    with Session(engine) as db:

        return db.scalar(
            select(func.count(RentalEvent.event_id))
            .where(
                RentalEvent.event_type == "checked_out"
            )
        )


# 第一組：正常借出

def test_normal_checkout(engine, prepared):

    booking_id, _ = prepared

    result = checkout(
        engine,
        booking_id,
    )

    assert result.status == "confirmed"

    assert len(result.rentals) == 2

    assert all(
        rental.status == "checked_out"
        for rental in result.rentals
    )


def test_checkout_preserves_payment(
    engine,
    prepared,
):

    booking_id, _ = prepared

    before = snapshot(engine)["payments"]

    checkout(engine, booking_id)

    assert snapshot(engine)["payments"] == before


def test_checkout_preserves_booking(
    engine,
    prepared,
):

    booking_id, _ = prepared

    before = snapshot(engine)["bookings"]

    checkout(engine, booking_id)

    assert snapshot(engine)["bookings"] == before


def test_checkout_preserves_unit_status(
    engine,
    prepared,
):

    booking_id, _ = prepared

    before = snapshot(engine)["equipment_units"]

    checkout(engine, booking_id)

    assert snapshot(engine)["equipment_units"] == before


def test_checkout_events_created(
    engine,
    prepared,
):

    booking_id, _ = prepared

    checkout(engine, booking_id)

    with Session(engine) as db:

        events = db.scalars(
            select(RentalEvent).where(
                RentalEvent.event_type == "checked_out"
            )
        ).all()

        assert len(events) == 2

        assert all(
            item.occurred_at == START_UTC
            for item in events
        )

        assert {
            item.rental_id for item in events
        } == set(
            get_rental_ids(engine, booking_id)
        )


def test_operator_identity_is_recorded(
    engine,
    prepared,
):

    booking_id, _ = prepared

    checkout(engine, booking_id)

    with Session(engine) as db:

        operator = db.scalar(
            select(User).where(
                User.id == account_id(100, UserRole.ADMIN)
            )
        )

        assert operator is not None

        events = db.scalars(
            select(RentalEvent).where(
                RentalEvent.event_type == "checked_out"
            )
        ).all()

        for item in events:

            assert (
                f"操作人員 ID：{operator.id}"
                in item.notes
            )


def test_checkout_keeps_inventory_occupied(
    engine,
    prepared,
):

    booking_id, _ = prepared

    checkout(engine, booking_id)

    with Session(engine) as db:

        result = availability_service.check_availability(
            db,
            equipment_id=1,
            start_at=datetime.fromisoformat(START),
            end_at=datetime.fromisoformat(END),
            quantity=3,
        )

        assert result["available_quantity"] == 2

        assert result["can_rent"] is False


# 第二組：權限驗證

def test_owner_can_checkout(engine, prepared):

    booking_id, _ = prepared

    result = checkout(
        engine,
        booking_id,
        make_owner(),
    )

    assert all(
        rental.status == "checked_out"
        for rental in result.rentals
    )


@pytest.mark.parametrize(
    "role,permissions",
    [
        (UserRole.CUSTOMER, []),
        (UserRole.CUSTOMER, ["checkout_rentals"]),
        (UserRole.ADMIN, []),
        (UserRole.ADMIN, ["view_rentals"]),
        (UserRole.ADMIN, ["return_rentals"]),
    ],
)
def test_permission_denied(
    engine,
    prepared,
    role,
    permissions,
):

    booking_id, _ = prepared

    identity = make_identity(
        number=300,
        role=role,
        permissions=permissions,
    )

    before = snapshot(engine)

    error = assert_error(
        engine,
        booking_id,
        "permission_denied",
        identity,
    )

    assert error.status_code == 403

    assert snapshot(engine) == before


@pytest.mark.parametrize(
    "role",
    [
        UserRole.CUSTOMER,
        UserRole.ADMIN,
        UserRole.OWNER,
    ],
)
def test_inactive_account(
    engine,
    prepared,
    role,
):

    booking_id, _ = prepared

    identity = make_identity(
        number=300,
        role=role,
        permissions=["checkout_rentals"],
        is_active=False,
    )

    error = assert_error(
        engine,
        booking_id,
        "account_inactive",
        identity,
    )

    assert error.status_code == 403


def test_operator_identity_conflict(
    engine,
    prepared,
):

    booking_id, _ = prepared

    identity = AuthenticatedUser(
        user_id=1,
        username="user-1",
        role=UserRole.ADMIN,
        is_active=True,
        permissions=frozenset(["checkout_rentals"]),
    )

    before = snapshot(engine)

    assert_error(
        engine,
        booking_id,
        "user_identity_conflict",
        identity,
    )

    assert snapshot(engine) == before


# 第三組：訂單狀態

def test_booking_not_found(engine, prepared):

    error = assert_error(
        engine,
        99999,
        "booking_not_found",
    )

    assert error.status_code == 404


@pytest.mark.parametrize(
    "status",
    [
        "pending_payment",
        "payment_verifying",
        "cancel_requested",
        "refunding",
        "canceled",
        "expired",
        "completed",
    ],
)
def test_invalid_booking_status(
    engine,
    prepared,
    status,
):

    booking_id, _ = prepared

    update_record(
        engine,
        Booking,
        booking_id,
        status=status,
    )

    before = snapshot(engine)

    assert_error(
        engine,
        booking_id,
        "booking_not_checkoutable",
    )

    assert snapshot(engine) == before


def test_booking_has_no_rentals(
    engine,
    prepared,
):

    booking_id, _ = prepared

    with Session(engine) as db:

        rentals = db.scalars(
            select(Rental).where(
                Rental.booking_id == booking_id
            )
        ).all()

        for rental in rentals:

            events = db.scalars(
                select(RentalEvent).where(
                    RentalEvent.rental_id
                    == rental.rental_id
                )
            ).all()

            for item in events:

                db.delete(item)

        db.flush()

        for rental in rentals:

            db.delete(rental)

        db.commit()

    assert_error(
        engine,
        booking_id,
        "booking_has_no_rentals",
    )


@pytest.mark.parametrize(
    "status",
    [
        "pending",
        "checked_out",
        "returned",
        "canceled",
    ],
)
def test_mixed_rental_status(
    engine,
    prepared,
    status,
):

    booking_id, _ = prepared

    rental_ids = get_rental_ids(
        engine,
        booking_id,
    )

    update_record(
        engine,
        Rental,
        rental_ids[0],
        status=status,
    )

    before = snapshot(engine)

    assert_error(
        engine,
        booking_id,
        "invalid_rental_status",
    )

    assert snapshot(engine) == before


# 第四組：付款狀態

@pytest.mark.parametrize(
    "status",
    [
        "pending",
        "failed",
        "expired",
        "refunding",
        "refunded",
        "refund_failed",
    ],
)
def test_payment_not_verified(
    engine,
    prepared,
    status,
):

    booking_id, payment_id = prepared

    update_record(
        engine,
        Payment,
        payment_id,
        status=status,
    )

    assert_error(
        engine,
        booking_id,
        "booking_payment_not_verified",
    )


def test_missing_payment(engine, prepared):

    booking_id, payment_id = prepared

    with Session(engine) as db:

        payment = db.get(
            Payment,
            payment_id,
        )

        db.delete(payment)

        db.commit()

    assert_error(
        engine,
        booking_id,
        "booking_payment_not_verified",
    )


@pytest.mark.parametrize(
    "values",
    [
        {"amount": 2399},
        {"amount": 2401},
        {"paid_at": None},
        {"provider_trade_no": None},
        {"provider_trade_no": ""},
        {"provider_trade_no": " "},
    ],
)
def test_invalid_payment_data(
    engine,
    prepared,
    values,
):

    booking_id, payment_id = prepared

    update_record(
        engine,
        Payment,
        payment_id,
        **values,
    )

    before = snapshot(engine)

    assert_error(
        engine,
        booking_id,
        "invalid_booking_payment",
    )

    assert snapshot(engine) == before


def test_multiple_paid_payments(
    engine,
    prepared,
):

    booking_id, _ = prepared

    add_payment(
        engine,
        booking_id,
        status="paid",
        provider_trade_no="SECOND-PAID-TRADE",
        paid_at=NOW,
    )

    assert_error(
        engine,
        booking_id,
        "booking_payment_not_verified",
    )


@pytest.mark.parametrize(
    "status",
    [
        "pending",
        "refunding",
        "refunded",
        "refund_failed",
    ],
)
def test_other_payment_requires_review(
    engine,
    prepared,
    status,
):

    booking_id, _ = prepared

    add_payment(
        engine,
        booking_id,
        status=status,
    )

    assert_error(
        engine,
        booking_id,
        "booking_payment_requires_review",
    )


@pytest.mark.parametrize(
    "status",
    ["failed", "expired"],
)
def test_previous_failed_payment_allowed(
    engine,
    prepared,
    status,
):

    booking_id, _ = prepared

    add_payment(
        engine,
        booking_id,
        status=status,
    )

    result = checkout(engine, booking_id)

    assert all(
        rental.status == "checked_out"
        for rental in result.rentals
    )


# 第五組：租借時間邊界

@pytest.mark.parametrize(
    "seconds",
    [-86400, -3600, -1],
)
def test_checkout_before_start(
    engine,
    prepared,
    monkeypatch,
    seconds,
):

    booking_id, _ = prepared

    monkeypatch.setattr(
        availability_service,
        "utc_now",
        lambda: START_UTC + timedelta(seconds=seconds),
    )

    before = snapshot(engine)

    assert_error(
        engine,
        booking_id,
        "rental_not_started",
    )

    assert snapshot(engine) == before


@pytest.mark.parametrize(
    "current_time",
    [
        START_UTC,
        START_UTC + timedelta(seconds=1),
        START_UTC + timedelta(days=1),
        END_UTC - timedelta(seconds=1),
    ],
)
def test_checkout_during_rental_period(
    engine,
    prepared,
    monkeypatch,
    current_time,
):

    booking_id, _ = prepared

    monkeypatch.setattr(
        availability_service,
        "utc_now",
        lambda: current_time,
    )

    result = checkout(engine, booking_id)

    assert all(
        rental.status == "checked_out"
        for rental in result.rentals
    )


@pytest.mark.parametrize(
    "seconds",
    [0, 1, 3600, 86400],
)
def test_checkout_at_or_after_end(
    engine,
    prepared,
    monkeypatch,
    seconds,
):

    booking_id, _ = prepared

    monkeypatch.setattr(
        availability_service,
        "utc_now",
        lambda: END_UTC + timedelta(seconds=seconds),
    )

    assert_error(
        engine,
        booking_id,
        "rental_period_ended",
    )


def test_one_rental_not_started_blocks_all(
    engine,
    prepared,
):

    booking_id, _ = prepared

    rental_ids = get_rental_ids(
        engine,
        booking_id,
    )

    update_record(
        engine,
        Rental,
        rental_ids[1],
        start_at=START_UTC + timedelta(hours=1),
    )

    before = snapshot(engine)

    assert_error(
        engine,
        booking_id,
        "rental_not_started",
    )

    assert snapshot(engine) == before


# 第六組：器材狀態

@pytest.mark.parametrize(
    "status",
    ["maintenance", "retired"],
)
def test_unavailable_unit_blocks_all(
    engine,
    prepared,
    status,
):

    booking_id, _ = prepared

    unit_ids = get_unit_ids(
        engine,
        booking_id,
    )

    update_record(
        engine,
        EquipmentUnit,
        unit_ids[1],
        unit_status=status,
    )

    before = snapshot(engine)

    assert_error(
        engine,
        booking_id,
        "reserved_unit_unavailable",
    )

    assert snapshot(engine) == before


def test_duplicate_reserved_unit(
    engine,
    prepared,
):

    booking_id, _ = prepared

    rental_ids = get_rental_ids(
        engine,
        booking_id,
    )

    unit_ids = get_unit_ids(
        engine,
        booking_id,
    )

    update_record(
        engine,
        Rental,
        rental_ids[1],
        unit_id=unit_ids[0],
    )

    assert_error(
        engine,
        booking_id,
        "duplicate_reserved_unit",
    )


# 建立刻意衝突的租借資料

def make_conflicting_rental(
    engine,
    original_booking_id,
    booking_status,
    rental_status,
    start_at=START_UTC,
    end_at=END_UTC,
    protected_payment=False,
):

    original_units = get_unit_ids(
        engine,
        original_booking_id,
    )

    with Session(engine) as db:

        original_booking = db.get(
            Booking,
            original_booking_id,
        )

        booking = Booking(
            booking_number="CONFLICT-BOOKING",
            user_id=original_booking.user_id,
            total_amount=1200,
            status=booking_status,
            payment_deadline_at=NOW + timedelta(minutes=15),
            created_at=NOW,
        )

        db.add(booking)

        db.flush()

        db.add(
            Rental(
                booking_id=booking.booking_id,
                unit_id=original_units[1],
                daily_rate_at_booking=600,
                start_at=start_at,
                end_at=end_at,
                rental_days=2,
                rental_amount=1200,
                status=rental_status,
                created_at=NOW,
            )
        )

        if protected_payment:

            db.add(
                Payment(
                    booking_id=booking.booking_id,
                    provider="ecpay",
                    merchant_trade_no="CONFLICT-PAYMENT",
                    amount=1200,
                    status="pending",
                    created_at=NOW,
                )
            )

        db.commit()


# 第七組：尚未歸還的器材

@pytest.mark.parametrize(
    "booking_status",
    [
        "confirmed",
        "canceled",
        "expired",
        "completed",
    ],
)
def test_outstanding_rental_blocks_checkout(
    engine,
    prepared,
    booking_status,
):

    booking_id, _ = prepared

    make_conflicting_rental(
        engine,
        booking_id,
        booking_status,
        "checked_out",
        start_at=START_UTC - timedelta(days=2),
        end_at=START_UTC - timedelta(days=1),
    )

    before = snapshot(engine)

    assert_error(
        engine,
        booking_id,
        "equipment_unit_not_returned",
    )

    assert snapshot(engine) == before


def test_overlapping_checked_out_rental(
    engine,
    prepared,
):

    booking_id, _ = prepared

    make_conflicting_rental(
        engine,
        booking_id,
        "confirmed",
        "checked_out",
    )

    assert_error(
        engine,
        booking_id,
        "equipment_unit_not_returned",
    )


# 第八組：有效預約衝突

@pytest.mark.parametrize(
    "booking_status,rental_status",
    [
        ("payment_verifying", "pending"),
        ("confirmed", "confirmed"),
        ("cancel_requested", "confirmed"),
        ("cancel_rejected", "confirmed"),
        ("refunding", "confirmed"),
    ],
)
def test_active_reservation_conflict(
    engine,
    prepared,
    booking_status,
    rental_status,
):

    booking_id, _ = prepared

    make_conflicting_rental(
        engine,
        booking_id,
        booking_status,
        rental_status,
    )

    before = snapshot(engine)

    assert_error(
        engine,
        booking_id,
        "reserved_unit_conflict",
    )

    assert snapshot(engine) == before


def test_expired_payment_protected_reservation(
    engine,
    prepared,
):

    booking_id, _ = prepared

    make_conflicting_rental(
        engine,
        booking_id,
        "pending_payment",
        "pending",
        protected_payment=True,
    )

    assert_error(
        engine,
        booking_id,
        "reserved_unit_conflict",
    )


def test_safely_expired_reservation_allowed(
    engine,
    prepared,
):

    booking_id, _ = prepared

    make_conflicting_rental(
        engine,
        booking_id,
        "pending_payment",
        "pending",
    )

    result = checkout(engine, booking_id)

    assert all(
        rental.status == "checked_out"
        for rental in result.rentals
    )


@pytest.mark.parametrize(
    "booking_status,rental_status",
    [
        ("canceled", "canceled"),
        ("expired", "canceled"),
        ("completed", "returned"),
    ],
)
def test_finished_rental_does_not_block(
    engine,
    prepared,
    booking_status,
    rental_status,
):

    booking_id, _ = prepared

    make_conflicting_rental(
        engine,
        booking_id,
        booking_status,
        rental_status,
    )

    result = checkout(engine, booking_id)

    assert all(
        rental.status == "checked_out"
        for rental in result.rentals
    )


def test_adjacent_future_reservation_allowed(
    engine,
    prepared,
):

    booking_id, _ = prepared

    make_conflicting_rental(
        engine,
        booking_id,
        "confirmed",
        "confirmed",
        start_at=END_UTC,
        end_at=END_UTC + timedelta(days=2),
    )

    result = checkout(engine, booking_id)

    assert all(
        rental.status == "checked_out"
        for rental in result.rentals
    )


# 第九組：重複借出

def test_repeated_checkout_is_idempotent(
    engine,
    prepared,
):

    booking_id, _ = prepared

    checkout(engine, booking_id)

    before = snapshot(engine)

    for _ in range(3):

        result = checkout(engine, booking_id)

        assert all(
            rental.status == "checked_out"
            for rental in result.rentals
        )

    assert count_checkout_events(engine) == 2

    assert snapshot(engine) == before


def test_repeated_checkout_after_end(
    engine,
    prepared,
    monkeypatch,
):

    booking_id, _ = prepared

    checkout(engine, booking_id)

    before = snapshot(engine)

    monkeypatch.setattr(
        availability_service,
        "utc_now",
        lambda: END_UTC + timedelta(days=1),
    )

    checkout(engine, booking_id)

    assert snapshot(engine) == before


def test_unauthorized_repeated_checkout(
    engine,
    prepared,
):

    booking_id, _ = prepared

    checkout(engine, booking_id)

    before = snapshot(engine)

    assert_error(
        engine,
        booking_id,
        "permission_denied",
        make_identity(number=300),
    )

    assert snapshot(engine) == before


# 第十組：交易原子性

def fail_checkout_event(
    mapper,
    connection,
    target,
):

    if target.event_type == "checked_out":

        raise IntegrityError(
            "Simulated checkout event failure",
            {},
            RuntimeError("Simulated database error"),
        )


def test_event_failure_rolls_back(
    engine,
    prepared,
):

    booking_id, _ = prepared

    before = snapshot(engine)

    event.listen(
        RentalEvent,
        "before_insert",
        fail_checkout_event,
    )

    try:

        assert_error(
            engine,
            booking_id,
            "booking_checkout_conflict",
        )

    finally:

        event.remove(
            RentalEvent,
            "before_insert",
            fail_checkout_event,
        )

    assert snapshot(engine) == before

    assert count_checkout_events(engine) == 0


def test_response_failure_rolls_back(
    engine,
    prepared,
    monkeypatch,
):

    booking_id, _ = prepared

    before = snapshot(engine)

    def fail_response(*args, **kwargs):

        raise RuntimeError(
            "Simulated response failure"
        )

    monkeypatch.setattr(
        rental_service,
        "build_booking_detail",
        fail_response,
    )

    with pytest.raises(
        RuntimeError,
        match="Simulated response failure",
    ):

        checkout(engine, booking_id)

    assert snapshot(engine) == before


def test_commit_failure_rolls_back(
    engine,
    prepared,
):

    booking_id, _ = prepared

    before = snapshot(engine)

    def fail_commit(session):

        raise RuntimeError(
            "Simulated commit failure"
        )

    with Session(engine) as db:

        event.listen(
            db,
            "before_commit",
            fail_commit,
        )

        try:

            with pytest.raises(
                RuntimeError,
                match="Simulated commit failure",
            ):

                checkout_booking(
                    db,
                    make_admin(),
                    booking_id,
                )

        finally:

            event.remove(
                db,
                "before_commit",
                fail_commit,
            )

        assert not db.in_transaction()

    assert snapshot(engine) == before


def test_checkout_can_retry_after_failure(
    engine,
    prepared,
):

    booking_id, _ = prepared

    event.listen(
        RentalEvent,
        "before_insert",
        fail_checkout_event,
    )

    try:

        assert_error(
            engine,
            booking_id,
            "booking_checkout_conflict",
        )

    finally:

        event.remove(
            RentalEvent,
            "before_insert",
            fail_checkout_event,
        )

    result = checkout(engine, booking_id)

    assert all(
        rental.status == "checked_out"
        for rental in result.rentals
    )

    assert count_checkout_events(engine) == 2


# 第十一組：並行借出

def test_concurrent_duplicate_checkout(
    engine,
    prepared,
):

    booking_id, _ = prepared

    barrier = Barrier(2)

    def worker():

        barrier.wait(timeout=10)

        result = checkout(
            engine,
            booking_id,
        )

        return [
            rental.status
            for rental in result.rentals
        ]

    with ThreadPoolExecutor(max_workers=2) as pool:

        first = pool.submit(worker)

        second = pool.submit(worker)

        results = [
            first.result(timeout=20),
            second.result(timeout=20),
        ]

    assert results == [
        ["checked_out", "checked_out"],
        ["checked_out", "checked_out"],
    ]

    assert count_checkout_events(engine) == 2


def test_local_demo_tools_create_admin_and_confirm_payment(engine, monkeypatch):
    from app import dev_tools
    from app.auth import local

    monkeypatch.setattr(dev_tools, "SessionLocal", lambda: Session(engine))
    monkeypatch.setattr(local, "hash_password", lambda password: "test-hash")
    admin_id = dev_tools.create_admin("demo_admin", "demo@example.com", "example-password")
    with pytest.raises(ValueError, match="Email 已註冊"):
        dev_tools.create_admin("demo_admin", "DEMO@example.com", "another-pass")
    with Session(engine) as db:
        admin = db.get(User, admin_id)
        assert db.get(Role, admin.role_id).name == "admin"
        # An Owner assigns permissions afterwards; a new admin starts with none.
        assert local.stored_grants(db, admin_id) == set()

    booking = make_booking(engine)
    dev_tools.simulate_payment(booking.booking_id)
    dev_tools.simulate_payment(booking.booking_id)
    with Session(engine) as db:
        assert db.get(Booking, booking.booking_id).status == "confirmed"
        payment = db.scalars(select(Payment).where(Payment.booking_id == booking.booking_id)).one()
        assert (payment.provider, payment.status) == ("local_demo", "paid")
