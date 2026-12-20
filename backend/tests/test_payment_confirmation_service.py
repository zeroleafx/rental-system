
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from threading import Barrier

import pytest

from sqlalchemy import event, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth.schemas import (
    AuthenticatedUser,
    UserRole,
)

from app.database import Base, make_engine

from app.models import (
    Booking,
    Equipment,
    EquipmentUnit,
    Payment,
    Rental,
    RentalEvent,
)

from app.schemas.booking import BookingCreate

from app.services import (
    availability_service,
    payment_confirmation_service,
)

from app.services.payment_confirmation_service import (
    confirm_booking_payment,
)

from app.services.rental_service import (
    BookingServiceError,
    create_booking,
)

from accounts import account_id, seed_accounts


NOW = datetime(2030, 1, 1, 0, 0)

START = "2030-01-10T10:00:00+08:00"

END = "2030-01-12T10:00:00+08:00"

AMOUNT = 2400

TRADE_NO = "PROVIDER-TEST-001"


# 建立獨立測試資料庫

@pytest.fixture
def engine(tmp_path, monkeypatch):

    database_path = (
        tmp_path / "payment_confirmation.db"
    )

    engine = make_engine(
        f"sqlite:///{database_path}"
    )

    Base.metadata.create_all(engine)
    seed_accounts(engine, "customer-{}")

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


# 建立測試使用者

def make_identity(number=1):

    return AuthenticatedUser(
        user_id=account_id(number),
        username=f"customer-{number}",
        role=UserRole.CUSTOMER,
        is_active=True,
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


# 建立訂單與付款紀錄

@pytest.fixture
def prepared(engine):

    booking = make_booking(engine)

    payment_id = add_payment(
        engine,
        booking.booking_id,
    )

    return booking.booking_id, payment_id


# 執行付款確認

def confirm(
    engine,
    booking_id,
    payment_id,
    amount=AMOUNT,
    trade_no=TRADE_NO,
):

    with Session(engine) as db:

        return confirm_booking_payment(
            db,
            booking_id,
            payment_id,
            amount,
            trade_no,
        )


# 檢查錯誤代碼

def assert_error(
    engine,
    booking_id,
    payment_id,
    expected_code,
    amount=AMOUNT,
    trade_no=TRADE_NO,
):

    with pytest.raises(BookingServiceError) as error:

        confirm(
            engine,
            booking_id,
            payment_id,
            amount,
            trade_no,
        )

    assert error.value.error_code == expected_code

    return error.value


# 修改訂單狀態

def set_booking_status(
    engine,
    booking_id,
    status,
):

    with Session(engine) as db:

        booking = db.get(
            Booking,
            booking_id,
        )

        booking.status = status

        db.commit()


# 修改所有租借項目的狀態

def set_rental_status(
    engine,
    booking_id,
    status,
):

    with Session(engine) as db:

        rentals = db.scalars(
            select(Rental).where(
                Rental.booking_id == booking_id
            )
        ).all()

        for rental in rentals:

            rental.status = status

        db.commit()


# 取得訂單的實體器材編號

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


# 取得資料庫快照

def snapshot(engine):

    with Session(engine) as db:

        models = (
            Booking,
            Rental,
            Payment,
            RentalEvent,
            EquipmentUnit,
        )

        result = {}

        for model in models:

            columns = list(
                model.__table__.columns
            )

            rows = db.execute(
                select(*columns)
                .order_by(columns[0])
            ).all()

            result[model.__tablename__] = [
                tuple(row)
                for row in rows
            ]

        return result


# 計算付款確認事件數量

def count_confirm_events(engine):

    with Session(engine) as db:

        return db.scalar(
            select(func.count(RentalEvent.event_id))
            .where(
                RentalEvent.event_type == "confirmed"
            )
        )


# 第一組：正常付款確認

def test_normal_payment_confirmation(
    engine,
    prepared,
):

    booking_id, payment_id = prepared

    result = confirm(
        engine,
        booking_id,
        payment_id,
    )

    assert result.status == "confirmed"

    assert result.total_amount == AMOUNT

    assert len(result.rentals) == 2

    assert all(
        rental.status == "confirmed"
        for rental in result.rentals
    )


def test_payment_record_is_updated(
    engine,
    prepared,
):

    booking_id, payment_id = prepared

    confirm(
        engine,
        booking_id,
        payment_id,
    )

    with Session(engine) as db:

        payment = db.get(
            Payment,
            payment_id,
        )

        assert payment.status == "paid"

        assert payment.provider_trade_no == TRADE_NO

        assert payment.paid_at == NOW

        assert payment.amount == AMOUNT


def test_confirmation_events_created(
    engine,
    prepared,
):

    booking_id, payment_id = prepared

    confirm(
        engine,
        booking_id,
        payment_id,
    )

    with Session(engine) as db:

        events = db.scalars(
            select(RentalEvent)
        ).all()

        assert len(events) == 2

        for item in events:

            assert item.event_type == "confirmed"

            assert item.occurred_at == NOW

            assert item.notes == "付款確認完成"


def test_confirmation_preserves_unit_status(
    engine,
    prepared,
):

    booking_id, payment_id = prepared

    before = snapshot(engine)["equipment_units"]

    confirm(
        engine,
        booking_id,
        payment_id,
    )

    after = snapshot(engine)["equipment_units"]

    assert after == before


def test_confirmation_preserves_reservation(
    engine,
    prepared,
):

    booking_id, payment_id = prepared

    before = get_unit_ids(
        engine,
        booking_id,
    )

    confirm(
        engine,
        booking_id,
        payment_id,
    )

    after = get_unit_ids(
        engine,
        booking_id,
    )

    assert after == before


def test_confirmed_inventory_remains_occupied(
    engine,
    prepared,
):

    booking_id, payment_id = prepared

    confirm(
        engine,
        booking_id,
        payment_id,
    )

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


# 第二組：付款金額驗證

@pytest.mark.parametrize(
    "amount",
    [
        -1,
        -100,
        True,
        False,
        2400.0,
        "2400",
        None,
        2**63,
    ],
)
def test_invalid_verified_amount(
    engine,
    prepared,
    amount,
):

    booking_id, payment_id = prepared

    error = assert_error(
        engine,
        booking_id,
        payment_id,
        "invalid_payment_amount",
        amount=amount,
    )

    assert error.status_code == 422


@pytest.mark.parametrize(
    "amount",
    [
        0,
        1,
        2399,
        2401,
        5000,
    ],
)
def test_verified_amount_mismatch(
    engine,
    prepared,
    amount,
):

    booking_id, payment_id = prepared

    before = snapshot(engine)

    assert_error(
        engine,
        booking_id,
        payment_id,
        "payment_amount_mismatch",
        amount=amount,
    )

    assert snapshot(engine) == before


def test_stored_payment_amount_mismatch(
    engine,
):

    booking = make_booking(engine)

    payment_id = add_payment(
        engine,
        booking.booking_id,
        amount=100,
    )

    assert_error(
        engine,
        booking.booking_id,
        payment_id,
        "payment_amount_mismatch",
    )


# 第三組：付款紀錄驗證

def test_booking_not_found(
    engine,
    prepared,
):

    _, payment_id = prepared

    error = assert_error(
        engine,
        99999,
        payment_id,
        "booking_not_found",
    )

    assert error.status_code == 404


def test_payment_not_found(
    engine,
    prepared,
):

    booking_id, _ = prepared

    error = assert_error(
        engine,
        booking_id,
        99999,
        "payment_not_found",
    )

    assert error.status_code == 404


def test_payment_belongs_to_other_booking(
    engine,
    prepared,
):

    _, payment_id = prepared

    other_booking = make_booking(
        engine,
        number=2,
    )

    assert_error(
        engine,
        other_booking.booking_id,
        payment_id,
        "payment_not_found",
    )


@pytest.mark.parametrize(
    "status",
    [
        "failed",
        "expired",
        "paid",
        "refunding",
        "refunded",
        "refund_failed",
    ],
)
def test_invalid_payment_status(
    engine,
    status,
):

    booking = make_booking(engine)

    payment_id = add_payment(
        engine,
        booking.booking_id,
        status=status,
    )

    assert_error(
        engine,
        booking.booking_id,
        payment_id,
        "payment_not_confirmable",
    )


# 第四組：交易編號驗證

@pytest.mark.parametrize(
    "trade_no",
    [
        "",
        " ",
        "\t",
        None,
        12345,
        True,
        "A" * 101,
    ],
)
def test_invalid_trade_number(
    engine,
    prepared,
    trade_no,
):

    booking_id, payment_id = prepared

    error = assert_error(
        engine,
        booking_id,
        payment_id,
        "invalid_provider_trade_no",
        trade_no=trade_no,
    )

    assert error.status_code == 422


def test_trade_number_is_trimmed(
    engine,
    prepared,
):

    booking_id, payment_id = prepared

    confirm(
        engine,
        booking_id,
        payment_id,
        trade_no="  PROVIDER-TEST-001  ",
    )

    with Session(engine) as db:

        payment = db.get(
            Payment,
            payment_id,
        )

        assert payment.provider_trade_no == TRADE_NO


def test_existing_trade_number_mismatch(
    engine,
):

    booking = make_booking(engine)

    payment_id = add_payment(
        engine,
        booking.booking_id,
        provider_trade_no="ORIGINAL-TRADE",
    )

    assert_error(
        engine,
        booking.booking_id,
        payment_id,
        "payment_trade_no_mismatch",
    )


def test_duplicate_provider_trade_number(
    engine,
    prepared,
):

    booking_id, payment_id = prepared

    other_booking = make_booking(
        engine,
        number=2,
    )

    add_payment(
        engine,
        other_booking.booking_id,
        provider_trade_no=TRADE_NO,
    )

    assert_error(
        engine,
        booking_id,
        payment_id,
        "duplicate_provider_trade_no",
    )


# 第五組：訂單狀態驗證

@pytest.mark.parametrize(
    "status",
    [
        "confirmed",
        "cancel_requested",
        "cancel_rejected",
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

    booking_id, payment_id = prepared

    set_booking_status(
        engine,
        booking_id,
        status,
    )

    before = snapshot(engine)

    assert_error(
        engine,
        booking_id,
        payment_id,
        "booking_not_confirmable",
    )

    assert snapshot(engine) == before


@pytest.mark.parametrize(
    "status",
    [
        "confirmed",
        "checked_out",
        "returned",
        "canceled",
    ],
)
def test_invalid_rental_status(
    engine,
    prepared,
    status,
):

    booking_id, payment_id = prepared

    set_rental_status(
        engine,
        booking_id,
        status,
    )

    assert_error(
        engine,
        booking_id,
        payment_id,
        "invalid_rental_status",
    )


def test_empty_booking_cannot_confirm(
    engine,
    prepared,
):

    booking_id, payment_id = prepared

    with Session(engine) as db:

        rentals = db.scalars(
            select(Rental).where(
                Rental.booking_id == booking_id
            )
        ).all()

        for rental in rentals:

            db.delete(rental)

        db.commit()

    assert_error(
        engine,
        booking_id,
        payment_id,
        "booking_has_no_rentals",
    )


# 第六組：付款期限驗證

@pytest.mark.parametrize(
    "minutes",
    [0, 1, 14],
)
def test_payment_before_deadline(
    engine,
    prepared,
    monkeypatch,
    minutes,
):

    booking_id, payment_id = prepared

    monkeypatch.setattr(
        availability_service,
        "utc_now",
        lambda: NOW + timedelta(minutes=minutes),
    )

    result = confirm(
        engine,
        booking_id,
        payment_id,
    )

    assert result.status == "confirmed"


@pytest.mark.parametrize(
    "minutes",
    [15, 16, 60],
)
def test_payment_at_or_after_deadline(
    engine,
    prepared,
    monkeypatch,
    minutes,
):

    booking_id, payment_id = prepared

    monkeypatch.setattr(
        availability_service,
        "utc_now",
        lambda: NOW + timedelta(minutes=minutes),
    )

    before = snapshot(engine)

    assert_error(
        engine,
        booking_id,
        payment_id,
        "payment_deadline_passed",
    )

    assert snapshot(engine) == before


def test_payment_verifying_can_confirm(
    engine,
    prepared,
    monkeypatch,
):

    booking_id, payment_id = prepared

    set_booking_status(
        engine,
        booking_id,
        "payment_verifying",
    )

    monkeypatch.setattr(
        availability_service,
        "utc_now",
        lambda: NOW + timedelta(minutes=30),
    )

    result = confirm(
        engine,
        booking_id,
        payment_id,
    )

    assert result.status == "confirmed"


def test_late_payment_preserves_inventory(
    engine,
    prepared,
    monkeypatch,
):

    booking_id, payment_id = prepared

    monkeypatch.setattr(
        availability_service,
        "utc_now",
        lambda: NOW + timedelta(minutes=30),
    )

    assert_error(
        engine,
        booking_id,
        payment_id,
        "payment_deadline_passed",
    )

    with Session(engine) as db:

        result = availability_service.check_availability(
            db,
            equipment_id=1,
            start_at=datetime.fromisoformat(START),
            end_at=datetime.fromisoformat(END),
            quantity=3,
        )

        assert result["available_quantity"] == 2


# 第七組：重複付款與冪等性

def test_repeated_confirmation_is_idempotent(
    engine,
    prepared,
):

    booking_id, payment_id = prepared

    confirm(
        engine,
        booking_id,
        payment_id,
    )

    before = snapshot(engine)

    for _ in range(3):

        result = confirm(
            engine,
            booking_id,
            payment_id,
        )

        assert result.status == "confirmed"

    assert count_confirm_events(engine) == 2

    assert snapshot(engine) == before


def test_repeated_confirmation_preserves_paid_at(
    engine,
    prepared,
    monkeypatch,
):

    booking_id, payment_id = prepared

    confirm(
        engine,
        booking_id,
        payment_id,
    )

    monkeypatch.setattr(
        availability_service,
        "utc_now",
        lambda: NOW + timedelta(hours=1),
    )

    confirm(
        engine,
        booking_id,
        payment_id,
    )

    with Session(engine) as db:

        payment = db.get(
            Payment,
            payment_id,
        )

        assert payment.paid_at == NOW


def test_repeated_callback_after_checkout(
    engine,
    prepared,
):

    booking_id, payment_id = prepared

    confirm(
        engine,
        booking_id,
        payment_id,
    )

    set_rental_status(
        engine,
        booking_id,
        "checked_out",
    )

    before = snapshot(engine)

    result = confirm(
        engine,
        booking_id,
        payment_id,
    )

    assert result.status == "confirmed"

    assert snapshot(engine) == before


def test_repeated_callback_after_return(
    engine,
    prepared,
):

    booking_id, payment_id = prepared

    confirm(
        engine,
        booking_id,
        payment_id,
    )

    set_booking_status(
        engine,
        booking_id,
        "completed",
    )

    set_rental_status(
        engine,
        booking_id,
        "returned",
    )

    before = snapshot(engine)

    result = confirm(
        engine,
        booking_id,
        payment_id,
    )

    assert result.status == "completed"

    assert snapshot(engine) == before


@pytest.mark.parametrize(
    "status",
    [
        "paid",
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

    booking_id, payment_id = prepared

    add_payment(
        engine,
        booking_id,
        status=status,
    )

    assert_error(
        engine,
        booking_id,
        payment_id,
        "booking_payment_requires_review",
    )


@pytest.mark.parametrize(
    "status",
    ["failed", "expired"],
)
def test_previous_failed_payment_allows_confirmation(
    engine,
    prepared,
    status,
):

    booking_id, payment_id = prepared

    add_payment(
        engine,
        booking_id,
        status=status,
    )

    result = confirm(
        engine,
        booking_id,
        payment_id,
    )

    assert result.status == "confirmed"


# 第八組：器材狀態與庫存衝突

@pytest.mark.parametrize(
    "status",
    ["maintenance", "retired"],
)
def test_reserved_unit_unavailable(
    engine,
    prepared,
    status,
):

    booking_id, payment_id = prepared

    unit_ids = get_unit_ids(
        engine,
        booking_id,
    )

    with Session(engine) as db:

        unit = db.get(
            EquipmentUnit,
            unit_ids[0],
        )

        unit.unit_status = status

        db.commit()

    before = snapshot(engine)

    assert_error(
        engine,
        booking_id,
        payment_id,
        "reserved_unit_unavailable",
    )

    assert snapshot(engine) == before


def test_duplicate_reserved_unit(
    engine,
    prepared,
):

    booking_id, payment_id = prepared

    with Session(engine) as db:

        rentals = db.scalars(
            select(Rental)
            .where(
                Rental.booking_id == booking_id
            )
            .order_by(Rental.rental_id)
        ).all()

        rentals[1].unit_id = rentals[0].unit_id

        db.commit()

    assert_error(
        engine,
        booking_id,
        payment_id,
        "duplicate_reserved_unit",
    )


def test_rental_period_ended(
    engine,
    prepared,
    monkeypatch,
):

    booking_id, payment_id = prepared

    set_booking_status(
        engine,
        booking_id,
        "payment_verifying",
    )

    monkeypatch.setattr(
        availability_service,
        "utc_now",
        lambda: NOW + timedelta(days=30),
    )

    assert_error(
        engine,
        booking_id,
        payment_id,
        "rental_period_ended",
    )


# 刻意建立其他訂單的器材分配衝突

def make_conflicting_booking(
    engine,
    original_booking_id,
    booking_status,
    rental_status,
    overdue=False,
):

    other_booking = make_booking(
        engine,
        number=2,
        quantity=1,
    )

    original_units = get_unit_ids(
        engine,
        original_booking_id,
    )

    with Session(engine) as db:

        booking = db.get(
            Booking,
            other_booking.booking_id,
        )

        booking.status = booking_status

        rental = db.scalar(
            select(Rental).where(
                Rental.booking_id
                == other_booking.booking_id
            )
        )

        rental.unit_id = original_units[0]

        rental.status = rental_status

        if overdue:

            rental.start_at = NOW - timedelta(days=2)

            rental.end_at = NOW - timedelta(days=1)

        db.commit()

    return other_booking.booking_id


@pytest.mark.parametrize(
    "booking_status,rental_status",
    [
        ("pending_payment", "pending"),
        ("payment_verifying", "pending"),
        ("confirmed", "confirmed"),
        ("cancel_requested", "confirmed"),
        ("cancel_rejected", "confirmed"),
        ("refunding", "confirmed"),
        ("confirmed", "checked_out"),
        ("canceled", "checked_out"),
    ],
)
def test_reserved_unit_conflict(
    engine,
    prepared,
    booking_status,
    rental_status,
):

    booking_id, payment_id = prepared

    make_conflicting_booking(
        engine,
        booking_id,
        booking_status,
        rental_status,
    )

    before = snapshot(engine)

    assert_error(
        engine,
        booking_id,
        payment_id,
        "reserved_unit_conflict",
    )

    assert snapshot(engine) == before


def test_overdue_checkout_blocks_confirmation(
    engine,
    prepared,
):

    booking_id, payment_id = prepared

    make_conflicting_booking(
        engine,
        booking_id,
        "confirmed",
        "checked_out",
        overdue=True,
    )

    assert_error(
        engine,
        booking_id,
        payment_id,
        "reserved_unit_conflict",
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

    booking_id, payment_id = prepared

    make_conflicting_booking(
        engine,
        booking_id,
        booking_status,
        rental_status,
    )

    result = confirm(
        engine,
        booking_id,
        payment_id,
    )

    assert result.status == "confirmed"


def test_safely_expired_reservation_does_not_block(
    engine,
    prepared,
    monkeypatch,
):

    booking_id, payment_id = prepared

    make_conflicting_booking(
        engine,
        booking_id,
        "pending_payment",
        "pending",
    )

    set_booking_status(
        engine,
        booking_id,
        "payment_verifying",
    )

    monkeypatch.setattr(
        availability_service,
        "utc_now",
        lambda: NOW + timedelta(minutes=30),
    )

    result = confirm(
        engine,
        booking_id,
        payment_id,
    )

    assert result.status == "confirmed"


# 第九組：交易原子性

def fail_event_insert(
    mapper,
    connection,
    target,
):

    raise IntegrityError(
        "Simulated confirmation event failure",
        {},
        RuntimeError("Simulated database error"),
    )


def test_event_failure_rolls_back_everything(
    engine,
    prepared,
):

    booking_id, payment_id = prepared

    before = snapshot(engine)

    event.listen(
        RentalEvent,
        "before_insert",
        fail_event_insert,
    )

    try:

        assert_error(
            engine,
            booking_id,
            payment_id,
            "payment_confirmation_conflict",
        )

    finally:

        event.remove(
            RentalEvent,
            "before_insert",
            fail_event_insert,
        )

    assert snapshot(engine) == before

    assert count_confirm_events(engine) == 0


def test_response_failure_rolls_back(
    engine,
    prepared,
    monkeypatch,
):

    booking_id, payment_id = prepared

    before = snapshot(engine)

    def fail_response(*args, **kwargs):

        raise RuntimeError(
            "Simulated response failure"
        )

    monkeypatch.setattr(
        payment_confirmation_service,
        "build_booking_detail",
        fail_response,
    )

    with pytest.raises(
        RuntimeError,
        match="Simulated response failure",
    ):

        confirm(
            engine,
            booking_id,
            payment_id,
        )

    assert snapshot(engine) == before


def test_commit_failure_rolls_back(
    engine,
    prepared,
):

    booking_id, payment_id = prepared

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

                confirm_booking_payment(
                    db,
                    booking_id,
                    payment_id,
                    AMOUNT,
                    TRADE_NO,
                )

        finally:

            event.remove(
                db,
                "before_commit",
                fail_commit,
            )

        assert not db.in_transaction()

    assert snapshot(engine) == before


def test_confirmation_can_retry_after_failure(
    engine,
    prepared,
):

    booking_id, payment_id = prepared

    event.listen(
        RentalEvent,
        "before_insert",
        fail_event_insert,
    )

    try:

        assert_error(
            engine,
            booking_id,
            payment_id,
            "payment_confirmation_conflict",
        )

    finally:

        event.remove(
            RentalEvent,
            "before_insert",
            fail_event_insert,
        )

    result = confirm(
        engine,
        booking_id,
        payment_id,
    )

    assert result.status == "confirmed"

    assert count_confirm_events(engine) == 2


# 第十組：並行付款通知

def test_concurrent_duplicate_callbacks(
    engine,
    prepared,
):

    booking_id, payment_id = prepared

    barrier = Barrier(2)

    def worker():

        barrier.wait(timeout=10)

        result = confirm(
            engine,
            booking_id,
            payment_id,
        )

        return result.status

    with ThreadPoolExecutor(max_workers=2) as pool:

        first = pool.submit(worker)

        second = pool.submit(worker)

        results = [
            first.result(timeout=20),
            second.result(timeout=20),
        ]

    assert results == [
        "confirmed",
        "confirmed",
    ]

    assert count_confirm_events(engine) == 2


def test_concurrent_different_payments(
    engine,
    prepared,
):

    booking_id, first_payment_id = prepared

    second_payment_id = add_payment(
        engine,
        booking_id,
    )

    barrier = Barrier(2)

    def worker(payment_id, trade_no):

        barrier.wait(timeout=10)

        try:

            confirm(
                engine,
                booking_id,
                payment_id,
                trade_no=trade_no,
            )

            return "success"

        except BookingServiceError as error:

            return error.error_code

    with ThreadPoolExecutor(max_workers=2) as pool:

        first = pool.submit(
            worker,
            first_payment_id,
            "TRADE-FIRST",
        )

        second = pool.submit(
            worker,
            second_payment_id,
            "TRADE-SECOND",
        )

        results = [
            first.result(timeout=20),
            second.result(timeout=20),
        ]

    assert sorted(results) == [
        "booking_not_confirmable",
        "success",
    ]

    with Session(engine) as db:

        paid_count = db.scalar(
            select(func.count(Payment.payment_id))
            .where(
                Payment.booking_id == booking_id,
                Payment.status == "paid",
            )
        )

        assert paid_count == 1

    assert count_confirm_events(engine) == 2


def test_concurrent_duplicate_trade_number(
    engine,
    prepared,
):

    first_booking_id, first_payment_id = prepared

    other_booking = make_booking(
        engine,
        number=2,
    )

    second_payment_id = add_payment(
        engine,
        other_booking.booking_id,
    )

    barrier = Barrier(2)

    def worker(booking_id, payment_id):

        barrier.wait(timeout=10)

        try:

            confirm(
                engine,
                booking_id,
                payment_id,
            )

            return "success"

        except BookingServiceError as error:

            return error.error_code

    with ThreadPoolExecutor(max_workers=2) as pool:

        first = pool.submit(
            worker,
            first_booking_id,
            first_payment_id,
        )

        second = pool.submit(
            worker,
            other_booking.booking_id,
            second_payment_id,
        )

        results = [
            first.result(timeout=20),
            second.result(timeout=20),
        ]

    assert sorted(results) == [
        "duplicate_provider_trade_no",
        "success",
    ]

    with Session(engine) as db:

        paid_count = db.scalar(
            select(func.count(Payment.payment_id))
            .where(
                Payment.status == "paid"
            )
        )

        assert paid_count == 1

    assert count_confirm_events(engine) == 2
