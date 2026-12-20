
from datetime import datetime, timedelta

import pytest

from sqlalchemy import func, select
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
from app.schemas.equipment_unit import UnitStatus

from app.services import availability_service

from app.services.payment_guard_service import (
    can_safely_expire_booking,
    has_payment_requiring_review,
)

from app.services.rental_service import (
    BookingServiceError,
    create_booking,
    expire_pending_bookings,
    get_my_booking,
    list_my_bookings,
    get_admin_booking,
    list_admin_bookings,
    cancel_my_booking,
)

from app.services.equipment_unit_service import (
    EquipmentUnitServiceError,
    has_unfinished_rentals,
    update_equipment_unit_status,
)

from app.services.transaction_service import (
    begin_write_transaction,
)

from accounts import account_id, seed_accounts


NOW = datetime(2030, 1, 1, 0, 0)

LATE = NOW + timedelta(minutes=16)

START = "2030-01-10T10:00:00+08:00"

END = "2030-01-12T10:00:00+08:00"


# 可以安全釋放的付款狀態

SAFE_PAYMENT_STATUSES = [
    None,
    "failed",
    "expired",
]


# 必須保留器材占用的付款狀態

PROTECTED_PAYMENT_STATUSES = [
    "pending",
    "paid",
    "refunding",
    "refunded",
    "refund_failed",
]


# 建立獨立測試資料庫

@pytest.fixture
def engine(tmp_path, monkeypatch):

    database_path = (
        tmp_path / "payment_consistency.db"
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
                    description="Test camera equipment",
                    is_listed=True,
                )
            )

            db.flush()

            db.add(
                EquipmentUnit(
                    unit_id=1,
                    equipment_id=1,
                    asset_tag="CAM-001",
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


def make_admin():

    return AuthenticatedUser(
        user_id=account_id(100, UserRole.ADMIN),
        username="customer-100",
        role=UserRole.ADMIN,
        permissions=frozenset(["view_rentals"]),
        is_active=True,
    )


# 建立預約

def make_booking(engine, number=1):

    booking_data = BookingCreate(
        items=[
            {
                "equipment_id": 1,
                "quantity": 1,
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


# 新增付款紀錄

def add_payment(
    engine,
    booking_id,
    payment_status,
):

    if payment_status is None:

        return

    with Session(engine) as db:

        count = db.scalar(
            select(func.count(Payment.payment_id))
        )

        db.add(
            Payment(
                booking_id=booking_id,
                provider="ecpay",
                merchant_trade_no=(
                    f"TEST-{booking_id}-{count + 1}"
                ),
                amount=1200,
                status=payment_status,
                created_at=NOW,
            )
        )

        db.commit()


# 模擬付款期限已過

def advance_time(monkeypatch, now=LATE):

    monkeypatch.setattr(
        availability_service,
        "utc_now",
        lambda: now,
    )


# 建立已超過付款期限的訂單

def prepare_booking(
    engine,
    monkeypatch,
    payment_status=None,
):

    booking = make_booking(engine)

    add_payment(
        engine,
        booking.booking_id,
        payment_status,
    )

    advance_time(monkeypatch)

    return booking


# 查詢可用庫存

def available_quantity(engine):

    with Session(engine) as db:

        result = availability_service.check_availability(
            db,
            equipment_id=1,
            start_at=datetime.fromisoformat(START),
            end_at=datetime.fromisoformat(END),
            quantity=1,
        )

        return result["available_quantity"]


# 執行自動逾期清理

def expire_bookings(engine):

    with Session(engine) as db:

        begin_write_transaction(db)

        count = expire_pending_bookings(
            db,
            availability_service.utc_now(),
        )

        db.commit()

        return count


# 取得資料庫實際狀態

def stored_status(engine, booking_id):

    with Session(engine) as db:

        booking = db.get(
            Booking,
            booking_id,
        )

        rental = db.scalar(
            select(Rental).where(
                Rental.booking_id == booking_id
            )
        )

        return booking.status, rental.status


# 計算取消事件數量

def count_cancel_events(engine, booking_id):

    with Session(engine) as db:

        return db.scalar(
            select(func.count(RentalEvent.event_id))
            .join(
                Rental,
                RentalEvent.rental_id
                == Rental.rental_id,
            )
            .where(
                Rental.booking_id == booking_id,
                RentalEvent.event_type == "canceled",
            )
        )


# 第一部分：共用付款保護規則

@pytest.mark.parametrize(
    "payment_status",
    SAFE_PAYMENT_STATUSES,
)
def test_safe_payment_can_expire(
    engine,
    monkeypatch,
    payment_status,
):

    booking = prepare_booking(
        engine,
        monkeypatch,
        payment_status,
    )

    with Session(engine) as db:

        assert not has_payment_requiring_review(
            db,
            booking.booking_id,
        )

        assert can_safely_expire_booking(
            db,
            booking.booking_id,
            LATE,
        )


@pytest.mark.parametrize(
    "payment_status",
    PROTECTED_PAYMENT_STATUSES,
)
def test_protected_payment_cannot_expire(
    engine,
    monkeypatch,
    payment_status,
):

    booking = prepare_booking(
        engine,
        monkeypatch,
        payment_status,
    )

    with Session(engine) as db:

        assert has_payment_requiring_review(
            db,
            booking.booking_id,
        )

        assert not can_safely_expire_booking(
            db,
            booking.booking_id,
            LATE,
        )


def test_before_deadline_cannot_expire(engine):

    booking = make_booking(engine)

    with Session(engine) as db:

        assert not can_safely_expire_booking(
            db,
            booking.booking_id,
            NOW + timedelta(minutes=14),
        )


def test_exact_deadline_can_expire(engine):

    booking = make_booking(engine)

    with Session(engine) as db:

        assert can_safely_expire_booking(
            db,
            booking.booking_id,
            NOW + timedelta(minutes=15),
        )


def test_missing_deadline_cannot_expire(engine):

    booking = make_booking(engine)

    with Session(engine) as db:

        stored = db.get(
            Booking,
            booking.booking_id,
        )

        stored.payment_deadline_at = None

        db.commit()

    with Session(engine) as db:

        assert not can_safely_expire_booking(
            db,
            booking.booking_id,
            LATE,
        )


# 第二部分：庫存查詢

@pytest.mark.parametrize(
    "payment_status",
    SAFE_PAYMENT_STATUSES,
)
def test_safe_payment_releases_availability(
    engine,
    monkeypatch,
    payment_status,
):

    prepare_booking(
        engine,
        monkeypatch,
        payment_status,
    )

    assert available_quantity(engine) == 1


@pytest.mark.parametrize(
    "payment_status",
    PROTECTED_PAYMENT_STATUSES,
)
def test_protected_payment_blocks_availability(
    engine,
    monkeypatch,
    payment_status,
):

    prepare_booking(
        engine,
        monkeypatch,
        payment_status,
    )

    assert available_quantity(engine) == 0


# 第三部分：自動逾期清理

@pytest.mark.parametrize(
    "payment_status",
    SAFE_PAYMENT_STATUSES,
)
def test_safe_booking_is_expired(
    engine,
    monkeypatch,
    payment_status,
):

    booking = prepare_booking(
        engine,
        monkeypatch,
        payment_status,
    )

    assert expire_bookings(engine) == 1

    assert stored_status(
        engine,
        booking.booking_id,
    ) == ("expired", "canceled")

    assert count_cancel_events(
        engine,
        booking.booking_id,
    ) == 1


@pytest.mark.parametrize(
    "payment_status",
    PROTECTED_PAYMENT_STATUSES,
)
def test_protected_booking_is_not_expired(
    engine,
    monkeypatch,
    payment_status,
):

    booking = prepare_booking(
        engine,
        monkeypatch,
        payment_status,
    )

    assert expire_bookings(engine) == 0

    assert stored_status(
        engine,
        booking.booking_id,
    ) == ("pending_payment", "pending")

    assert count_cancel_events(
        engine,
        booking.booking_id,
    ) == 0


def test_repeated_expiration_is_idempotent(
    engine,
    monkeypatch,
):

    booking = prepare_booking(
        engine,
        monkeypatch,
    )

    assert expire_bookings(engine) == 1

    assert expire_bookings(engine) == 0

    assert count_cancel_events(
        engine,
        booking.booking_id,
    ) == 1


def test_expiration_event_uses_current_time(
    engine,
    monkeypatch,
):

    prepare_booking(
        engine,
        monkeypatch,
    )

    expire_bookings(engine)

    with Session(engine) as db:

        event = db.scalar(
            select(RentalEvent)
        )

        assert event.occurred_at == LATE

        assert event.notes == "等待付款逾期"


# 第四部分：重新預約

@pytest.mark.parametrize(
    "payment_status",
    SAFE_PAYMENT_STATUSES,
)
def test_safe_booking_allows_reallocation(
    engine,
    monkeypatch,
    payment_status,
):

    first = prepare_booking(
        engine,
        monkeypatch,
        payment_status,
    )

    second = make_booking(
        engine,
        number=2,
    )

    assert second.status == "pending_payment"

    assert stored_status(
        engine,
        first.booking_id,
    ) == ("expired", "canceled")

    assert available_quantity(engine) == 0


@pytest.mark.parametrize(
    "payment_status",
    PROTECTED_PAYMENT_STATUSES,
)
def test_protected_booking_prevents_reallocation(
    engine,
    monkeypatch,
    payment_status,
):

    first = prepare_booking(
        engine,
        monkeypatch,
        payment_status,
    )

    with pytest.raises(BookingServiceError) as error:

        make_booking(
            engine,
            number=2,
        )

    assert error.value.status_code == 409

    assert error.value.error_code == (
        "insufficient_inventory"
    )

    assert stored_status(
        engine,
        first.booking_id,
    ) == ("pending_payment", "pending")

    with Session(engine) as db:

        count = db.scalar(
            select(func.count(Booking.booking_id))
        )

        assert count == 1


# 第五部分：個人訂單顯示

@pytest.mark.parametrize(
    "payment_status",
    SAFE_PAYMENT_STATUSES,
)
def test_safe_booking_displays_expired(
    engine,
    monkeypatch,
    payment_status,
):

    booking = prepare_booking(
        engine,
        monkeypatch,
        payment_status,
    )

    with Session(engine) as db:

        detail = get_my_booking(
            db,
            make_identity(),
            booking.booking_id,
        )

        results = list_my_bookings(
            db,
            make_identity(),
        )

        assert detail.status == "expired"

        assert detail.rentals[0].status == "canceled"

        assert results[0].status == "expired"


@pytest.mark.parametrize(
    "payment_status",
    PROTECTED_PAYMENT_STATUSES,
)
def test_protected_booking_displays_pending(
    engine,
    monkeypatch,
    payment_status,
):

    booking = prepare_booking(
        engine,
        monkeypatch,
        payment_status,
    )

    with Session(engine) as db:

        detail = get_my_booking(
            db,
            make_identity(),
            booking.booking_id,
        )

        results = list_my_bookings(
            db,
            make_identity(),
        )

        assert detail.status == "pending_payment"

        assert detail.rentals[0].status == "pending"

        assert results[0].status == "pending_payment"


# 第六部分：管理員查詢與篩選

@pytest.mark.parametrize(
    "payment_status",
    SAFE_PAYMENT_STATUSES,
)
def test_admin_filters_safe_expired_booking(
    engine,
    monkeypatch,
    payment_status,
):

    booking = prepare_booking(
        engine,
        monkeypatch,
        payment_status,
    )

    with Session(engine) as db:

        expired = list_admin_bookings(
            db,
            make_admin(),
            booking_status="expired",
        )

        pending = list_admin_bookings(
            db,
            make_admin(),
            booking_status="pending_payment",
        )

        detail = get_admin_booking(
            db,
            make_admin(),
            booking.booking_id,
        )

        assert len(expired) == 1

        assert expired[0].status == "expired"

        assert pending == []

        assert detail.status == "expired"

        assert detail.rentals[0].status == "canceled"


@pytest.mark.parametrize(
    "payment_status",
    PROTECTED_PAYMENT_STATUSES,
)
def test_admin_filters_protected_booking(
    engine,
    monkeypatch,
    payment_status,
):

    booking = prepare_booking(
        engine,
        monkeypatch,
        payment_status,
    )

    with Session(engine) as db:

        expired = list_admin_bookings(
            db,
            make_admin(),
            booking_status="expired",
        )

        pending = list_admin_bookings(
            db,
            make_admin(),
            booking_status="pending_payment",
        )

        detail = get_admin_booking(
            db,
            make_admin(),
            booking.booking_id,
        )

        assert expired == []

        assert len(pending) == 1

        assert pending[0].status == "pending_payment"

        assert detail.status == "pending_payment"

        assert detail.rentals[0].status == "pending"


# 第七部分：器材狀態更新

@pytest.mark.parametrize(
    "payment_status",
    SAFE_PAYMENT_STATUSES,
)
def test_safe_booking_allows_maintenance(
    engine,
    monkeypatch,
    payment_status,
):

    prepare_booking(
        engine,
        monkeypatch,
        payment_status,
    )

    with Session(engine) as db:

        assert not has_unfinished_rentals(
            db,
            1,
        )

    with Session(engine) as db:

        unit = update_equipment_unit_status(
            db,
            1,
            UnitStatus.MAINTENANCE,
        )

        assert unit.unit_status == "maintenance"


@pytest.mark.parametrize(
    "payment_status",
    PROTECTED_PAYMENT_STATUSES,
)
def test_protected_booking_blocks_maintenance(
    engine,
    monkeypatch,
    payment_status,
):

    prepare_booking(
        engine,
        monkeypatch,
        payment_status,
    )

    with Session(engine) as db:

        assert has_unfinished_rentals(
            db,
            1,
        )

    with Session(engine) as db:

        with pytest.raises(
            EquipmentUnitServiceError
        ) as error:

            update_equipment_unit_status(
                db,
                1,
                UnitStatus.MAINTENANCE,
            )

        assert error.value.status_code == 409

        assert error.value.error_code == (
            "equipment_unit_has_active_rentals"
        )

    with Session(engine) as db:

        unit = db.get(EquipmentUnit, 1)

        assert unit.unit_status == "available"


# 第八部分：取消與付款一致性

@pytest.mark.parametrize(
    "payment_status",
    SAFE_PAYMENT_STATUSES,
)
def test_safe_expired_booking_can_cancel(
    engine,
    monkeypatch,
    payment_status,
):

    booking = prepare_booking(
        engine,
        monkeypatch,
        payment_status,
    )

    with Session(engine) as db:

        result = cancel_my_booking(
            db,
            make_identity(),
            booking.booking_id,
        )

        assert result.status == "expired"

        assert result.rentals[0].status == "canceled"


@pytest.mark.parametrize(
    "payment_status",
    PROTECTED_PAYMENT_STATUSES,
)
def test_protected_expired_booking_cannot_cancel(
    engine,
    monkeypatch,
    payment_status,
):

    booking = prepare_booking(
        engine,
        monkeypatch,
        payment_status,
    )

    with Session(engine) as db:

        with pytest.raises(BookingServiceError) as error:

            cancel_my_booking(
                db,
                make_identity(),
                booking.booking_id,
            )

        assert error.value.error_code == (
            "payment_requires_review"
        )

    assert stored_status(
        engine,
        booking.booking_id,
    ) == ("pending_payment", "pending")

    assert count_cancel_events(
        engine,
        booking.booking_id,
    ) == 0


# 第九部分：多筆付款紀錄

def test_multiple_failed_payments_can_expire(
    engine,
    monkeypatch,
):

    booking = make_booking(engine)

    add_payment(
        engine,
        booking.booking_id,
        "failed",
    )

    add_payment(
        engine,
        booking.booking_id,
        "expired",
    )

    advance_time(monkeypatch)

    assert available_quantity(engine) == 1

    assert expire_bookings(engine) == 1


@pytest.mark.parametrize(
    "protected_status",
    PROTECTED_PAYMENT_STATUSES,
)
def test_one_protected_payment_blocks_release(
    engine,
    monkeypatch,
    protected_status,
):

    booking = make_booking(engine)

    add_payment(
        engine,
        booking.booking_id,
        "failed",
    )

    add_payment(
        engine,
        booking.booking_id,
        protected_status,
    )

    advance_time(monkeypatch)

    assert available_quantity(engine) == 0

    assert expire_bookings(engine) == 0

    with Session(engine) as db:

        assert not can_safely_expire_booking(
            db,
            booking.booking_id,
            LATE,
        )


# 第十部分：異常 Rental 狀態

@pytest.mark.parametrize(
    "rental_status",
    [
        "confirmed",
        "checked_out",
        "returned",
        "canceled",
    ],
)
def test_non_pending_rental_prevents_auto_expiration(
    engine,
    monkeypatch,
    rental_status,
):

    booking = make_booking(engine)

    with Session(engine) as db:

        rental = db.scalar(
            select(Rental).where(
                Rental.booking_id == booking.booking_id
            )
        )

        rental.status = rental_status

        db.commit()

    advance_time(monkeypatch)

    assert expire_bookings(engine) == 0

    with Session(engine) as db:

        assert not can_safely_expire_booking(
            db,
            booking.booking_id,
            LATE,
        )

    assert stored_status(
        engine,
        booking.booking_id,
    ) == ("pending_payment", rental_status)


def test_confirmed_rental_still_blocks_inventory(
    engine,
    monkeypatch,
):

    booking = make_booking(engine)

    with Session(engine) as db:

        rental = db.scalar(
            select(Rental).where(
                Rental.booking_id == booking.booking_id
            )
        )

        rental.status = "confirmed"

        db.commit()

    advance_time(monkeypatch)

    assert available_quantity(engine) == 0


# 第十一部分：付款狀態更新後重新判斷

def test_failed_payment_releases_previous_hold(
    engine,
    monkeypatch,
):

    booking = prepare_booking(
        engine,
        monkeypatch,
        "pending",
    )

    assert available_quantity(engine) == 0

    with Session(engine) as db:

        payment = db.scalar(
            select(Payment).where(
                Payment.booking_id == booking.booking_id
            )
        )

        payment.status = "failed"

        db.commit()

    assert available_quantity(engine) == 1

    assert expire_bookings(engine) == 1


# 第十二部分：查詢不得修改資料庫

def test_consistency_queries_are_read_only(
    engine,
    monkeypatch,
):

    booking = prepare_booking(
        engine,
        monkeypatch,
        "failed",
    )

    assert available_quantity(engine) == 1

    with Session(engine) as db:

        get_my_booking(
            db,
            make_identity(),
            booking.booking_id,
        )

        list_my_bookings(
            db,
            make_identity(),
        )

        get_admin_booking(
            db,
            make_admin(),
            booking.booking_id,
        )

        list_admin_bookings(
            db,
            make_admin(),
        )

        has_unfinished_rentals(
            db,
            1,
        )

    assert stored_status(
        engine,
        booking.booking_id,
    ) == ("pending_payment", "pending")

    assert count_cancel_events(
        engine,
        booking.booking_id,
    ) == 0

    with Session(engine) as db:

        payment = db.scalar(
            select(Payment)
        )

        assert payment.status == "failed"
