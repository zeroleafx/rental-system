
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

from app.services import availability_service

from app.services.rental_service import (
    BookingServiceError,
    create_booking,
    cancel_my_booking,
)

from accounts import account_id, seed_accounts


NOW = datetime(2030, 1, 1, 0, 0)

START = "2030-01-10T10:00:00+08:00"

END = "2030-01-12T10:00:00+08:00"


# 建立獨立測試資料庫

@pytest.fixture
def engine(tmp_path, monkeypatch):

    database_path = tmp_path / "booking_cancel.db"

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

            for number in range(1, 4):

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

def make_identity(
    number=1,
    is_active=True,
):

    return AuthenticatedUser(
        user_id=account_id(number),
        username=f"customer-{number}",
        role=UserRole.CUSTOMER,
        is_active=is_active,
    )


# 建立測試訂單

def make_booking(
    engine,
    number=1,
    quantity=1,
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


# 執行取消訂單

def cancel_booking(
    engine,
    booking_id,
    number=1,
    is_active=True,
):

    with Session(engine) as db:

        return cancel_my_booking(
            db,
            make_identity(number, is_active),
            booking_id,
        )


# 修改測試訂單狀態

def set_status(
    engine,
    booking_id,
    booking_status,
    rental_status=None,
):

    with Session(engine) as db:

        booking = db.get(
            Booking,
            booking_id,
        )

        booking.status = booking_status

        if rental_status is not None:

            rentals = db.scalars(
                select(Rental).where(
                    Rental.booking_id == booking_id
                )
            ).all()

            for rental in rentals:

                rental.status = rental_status

        db.commit()


# 新增測試付款紀錄

def add_payment(
    engine,
    booking_id,
    payment_status,
):

    with Session(engine) as db:

        db.add(
            Payment(
                booking_id=booking_id,
                provider="ecpay",
                merchant_trade_no=f"TEST-{booking_id}",
                amount=1200,
                status=payment_status,
                created_at=NOW,
            )
        )

        db.commit()


# 取得資料庫實際狀態

def get_stored_status(engine, booking_id):

    with Session(engine) as db:

        booking = db.get(
            Booking,
            booking_id,
        )

        rentals = db.scalars(
            select(Rental)
            .where(
                Rental.booking_id == booking_id
            )
            .order_by(Rental.rental_id)
        ).all()

        return (
            booking.status,
            [rental.status for rental in rentals],
        )


# 計算指定訂單的取消事件數量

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


# 測試 1：取消未付款訂單

def test_cancel_pending_booking(engine):

    booking = make_booking(engine)

    result = cancel_booking(
        engine,
        booking.booking_id,
    )

    assert result.status == "canceled"

    assert result.rentals[0].status == "canceled"


# 測試 2：確認取消結果已寫入資料庫

def test_cancel_persists_to_database(engine):

    booking = make_booking(engine)

    cancel_booking(
        engine,
        booking.booking_id,
    )

    assert get_stored_status(
        engine,
        booking.booking_id,
    ) == ("canceled", ["canceled"])


# 測試 3：取消多件器材

def test_cancel_multiple_rentals(engine):

    booking = make_booking(
        engine,
        quantity=3,
    )

    result = cancel_booking(
        engine,
        booking.booking_id,
    )

    assert result.status == "canceled"

    assert len(result.rentals) == 3

    assert all(
        rental.status == "canceled"
        for rental in result.rentals
    )


# 測試 4：每件器材都新增取消事件

def test_cancel_creates_rental_events(engine):

    booking = make_booking(
        engine,
        quantity=3,
    )

    cancel_booking(
        engine,
        booking.booking_id,
    )

    assert count_cancel_events(
        engine,
        booking.booking_id,
    ) == 3


# 測試 5：取消事件內容

def test_cancel_event_details(engine):

    booking = make_booking(engine)

    cancel_booking(
        engine,
        booking.booking_id,
    )

    with Session(engine) as db:

        event = db.scalar(
            select(RentalEvent)
        )

        assert event.event_type == "canceled"

        assert event.occurred_at == NOW

        assert event.notes == "顧客取消未付款訂單"


# 測試 6：取消後不改變原本租金

def test_cancel_preserves_amount(engine):

    booking = make_booking(engine)

    result = cancel_booking(
        engine,
        booking.booking_id,
    )

    assert result.total_amount == 1200

    assert result.rentals[0].rental_amount == 1200


# 測試 7：取消後不修改器材實體狀態

def test_cancel_preserves_unit_status(engine):

    booking = make_booking(engine)

    cancel_booking(
        engine,
        booking.booking_id,
    )

    with Session(engine) as db:

        units = db.scalars(
            select(EquipmentUnit)
        ).all()

        assert all(
            unit.unit_status == "available"
            for unit in units
        )


# 測試 8：重複取消不新增事件

def test_repeated_cancel_is_idempotent(engine):

    booking = make_booking(engine)

    for _ in range(3):

        result = cancel_booking(
            engine,
            booking.booking_id,
        )

        assert result.status == "canceled"

    assert count_cancel_events(
        engine,
        booking.booking_id,
    ) == 1


# 測試 9：取消後可以重新預約

def test_cancel_releases_inventory(engine):

    booking = make_booking(
        engine,
        quantity=3,
    )

    with pytest.raises(BookingServiceError) as error:

        make_booking(engine, number=2)

    assert error.value.error_code == (
        "insufficient_inventory"
    )

    cancel_booking(
        engine,
        booking.booking_id,
    )

    second = make_booking(
        engine,
        number=2,
        quantity=3,
    )

    assert second.status == "pending_payment"

    assert len(second.rentals) == 3


# 測試 10：取消已逾期訂單

def test_cancel_expired_booking(engine, monkeypatch):

    booking = make_booking(engine)

    monkeypatch.setattr(
        availability_service,
        "utc_now",
        lambda: NOW + timedelta(minutes=16),
    )

    result = cancel_booking(
        engine,
        booking.booking_id,
    )

    assert result.status == "expired"

    assert result.rentals[0].status == "canceled"

    assert get_stored_status(
        engine,
        booking.booking_id,
    ) == ("expired", ["canceled"])


# 測試 11：剛好到付款期限

def test_cancel_at_exact_deadline(engine, monkeypatch):

    booking = make_booking(engine)

    monkeypatch.setattr(
        availability_service,
        "utc_now",
        lambda: NOW + timedelta(minutes=15),
    )

    result = cancel_booking(
        engine,
        booking.booking_id,
    )

    assert result.status == "expired"


# 測試 12：付款期限之前取消

def test_cancel_before_deadline(engine, monkeypatch):

    booking = make_booking(engine)

    monkeypatch.setattr(
        availability_service,
        "utc_now",
        lambda: NOW + timedelta(minutes=14),
    )

    result = cancel_booking(
        engine,
        booking.booking_id,
    )

    assert result.status == "canceled"


# 測試 13：重複取消逾期訂單

def test_repeated_expired_cancel(engine, monkeypatch):

    booking = make_booking(engine)

    monkeypatch.setattr(
        availability_service,
        "utc_now",
        lambda: NOW + timedelta(minutes=16),
    )

    for _ in range(2):

        result = cancel_booking(
            engine,
            booking.booking_id,
        )

        assert result.status == "expired"

    assert count_cancel_events(
        engine,
        booking.booking_id,
    ) == 1


# 測試 14：已確認訂單申請取消

def test_confirmed_booking_requests_cancel(engine):

    booking = make_booking(engine)

    set_status(
        engine,
        booking.booking_id,
        "confirmed",
        "confirmed",
    )

    result = cancel_booking(
        engine,
        booking.booking_id,
    )

    assert result.status == "cancel_requested"

    assert result.rentals[0].status == "confirmed"


# 測試 15：取消申請已寫入資料庫

def test_cancel_request_persists(engine):

    booking = make_booking(engine)

    set_status(
        engine,
        booking.booking_id,
        "confirmed",
        "confirmed",
    )

    cancel_booking(
        engine,
        booking.booking_id,
    )

    assert get_stored_status(
        engine,
        booking.booking_id,
    ) == (
        "cancel_requested",
        ["confirmed"],
    )


# 測試 16：申請取消不新增正式取消事件

def test_cancel_request_has_no_cancel_event(engine):

    booking = make_booking(engine)

    set_status(
        engine,
        booking.booking_id,
        "confirmed",
        "confirmed",
    )

    cancel_booking(
        engine,
        booking.booking_id,
    )

    assert count_cancel_events(
        engine,
        booking.booking_id,
    ) == 0


# 測試 17：重複申請取消

def test_repeated_cancel_request(engine):

    booking = make_booking(engine)

    set_status(
        engine,
        booking.booking_id,
        "confirmed",
        "confirmed",
    )

    for _ in range(3):

        result = cancel_booking(
            engine,
            booking.booking_id,
        )

        assert result.status == "cancel_requested"

    assert count_cancel_events(
        engine,
        booking.booking_id,
    ) == 0


# 測試 18：取消申請仍保留器材占用

def test_cancel_request_keeps_inventory(engine):

    booking = make_booking(
        engine,
        quantity=3,
    )

    set_status(
        engine,
        booking.booking_id,
        "confirmed",
        "confirmed",
    )

    cancel_booking(
        engine,
        booking.booking_id,
    )

    with pytest.raises(BookingServiceError) as error:

        make_booking(engine, number=2)

    assert error.value.error_code == (
        "insufficient_inventory"
    )


# 測試 19：禁止取消其他人的訂單

def test_cannot_cancel_other_users_booking(engine):

    booking = make_booking(engine, number=1)

    make_booking(engine, number=2)

    with pytest.raises(BookingServiceError) as error:

        cancel_booking(
            engine,
            booking.booking_id,
            number=2,
        )

    assert error.value.status_code == 404

    assert error.value.error_code == "booking_not_found"

    assert get_stored_status(
        engine,
        booking.booking_id,
    ) == ("pending_payment", ["pending"])


# 測試 20：未知使用者不能取消訂單

def test_unknown_user_cannot_cancel(engine):

    booking = make_booking(engine)

    with pytest.raises(BookingServiceError) as error:

        cancel_booking(
            engine,
            booking.booking_id,
            number=99,
        )

    assert error.value.status_code == 404


# 測試 21：不存在的訂單

def test_missing_booking(engine):

    make_booking(engine)

    with pytest.raises(BookingServiceError) as error:

        cancel_booking(engine, 999999)

    assert error.value.status_code == 404


# 測試 22：停用帳號不能取消

def test_inactive_user_cannot_cancel(engine):

    booking = make_booking(engine)

    with pytest.raises(BookingServiceError) as error:

        cancel_booking(
            engine,
            booking.booking_id,
            is_active=False,
        )

    assert error.value.status_code == 403


# 測試 23：已借出或歸還的器材

@pytest.mark.parametrize(
    "rental_status",
    [
        "checked_out",
        "returned",
    ],
)
def test_started_rental_cannot_cancel(
    engine,
    rental_status,
):

    booking = make_booking(engine)

    set_status(
        engine,
        booking.booking_id,
        "confirmed",
        rental_status,
    )

    with pytest.raises(BookingServiceError) as error:

        cancel_booking(
            engine,
            booking.booking_id,
        )

    assert error.value.status_code == 409

    assert error.value.error_code == (
        "booking_already_started"
    )


# 測試 24：不允許取消的訂單狀態

@pytest.mark.parametrize(
    "booking_status",
    [
        "payment_verifying",
        "cancel_rejected",
        "refunding",
        "completed",
    ],
)
def test_invalid_booking_status(
    engine,
    booking_status,
):

    booking = make_booking(engine)

    set_status(
        engine,
        booking.booking_id,
        booking_status,
    )

    with pytest.raises(BookingServiceError) as error:

        cancel_booking(
            engine,
            booking.booking_id,
        )

    assert error.value.status_code == 409

    assert error.value.error_code == (
        "booking_not_cancelable"
    )


# 測試 25：未付款訂單的 Rental 狀態異常

def test_invalid_pending_rental_status(engine):

    booking = make_booking(engine)

    set_status(
        engine,
        booking.booking_id,
        "pending_payment",
        "confirmed",
    )

    with pytest.raises(BookingServiceError) as error:

        cancel_booking(
            engine,
            booking.booking_id,
        )

    assert error.value.error_code == (
        "invalid_rental_status"
    )


# 測試 26：已確認訂單的 Rental 狀態異常

def test_invalid_confirmed_rental_status(engine):

    booking = make_booking(engine)

    set_status(
        engine,
        booking.booking_id,
        "confirmed",
        "pending",
    )

    with pytest.raises(BookingServiceError) as error:

        cancel_booking(
            engine,
            booking.booking_id,
        )

    assert error.value.error_code == (
        "invalid_rental_status"
    )


# 測試 27：有金流疑慮時禁止直接取消

@pytest.mark.parametrize(
    "payment_status",
    [
        "pending",
        "paid",
        "refunding",
        "refunded",
        "refund_failed",
    ],
)
def test_payment_requires_review(
    engine,
    payment_status,
):

    booking = make_booking(engine)

    add_payment(
        engine,
        booking.booking_id,
        payment_status,
    )

    with pytest.raises(BookingServiceError) as error:

        cancel_booking(
            engine,
            booking.booking_id,
        )

    assert error.value.status_code == 409

    assert error.value.error_code == (
        "payment_requires_review"
    )

    assert get_stored_status(
        engine,
        booking.booking_id,
    ) == ("pending_payment", ["pending"])

    assert count_cancel_events(
        engine,
        booking.booking_id,
    ) == 0


# 測試 28：付款失敗或逾期可以取消

@pytest.mark.parametrize(
    "payment_status",
    [
        "failed",
        "expired",
    ],
)
def test_failed_payment_can_cancel(
    engine,
    payment_status,
):

    booking = make_booking(engine)

    add_payment(
        engine,
        booking.booking_id,
        payment_status,
    )

    result = cancel_booking(
        engine,
        booking.booking_id,
    )

    assert result.status == "canceled"


# 測試 29：取消不直接修改付款紀錄

def test_cancel_preserves_payment_record(engine):

    booking = make_booking(engine)

    add_payment(
        engine,
        booking.booking_id,
        "failed",
    )

    cancel_booking(
        engine,
        booking.booking_id,
    )

    with Session(engine) as db:

        payment = db.scalar(
            select(Payment).where(
                Payment.booking_id
                == booking.booking_id
            )
        )

        assert payment.status == "failed"

        assert payment.amount == 1200


# 測試 30：取消失敗後不影響其他訂單

def test_failed_cancel_preserves_other_booking(engine):

    first = make_booking(engine, number=1)

    second = make_booking(engine, number=2)

    with pytest.raises(BookingServiceError):

        cancel_booking(
            engine,
            first.booking_id,
            number=2,
        )

    assert get_stored_status(
        engine,
        first.booking_id,
    ) == ("pending_payment", ["pending"])

    assert get_stored_status(
        engine,
        second.booking_id,
    ) == ("pending_payment", ["pending"])


# 測試 31：取消失敗後仍可正常操作

def test_valid_cancel_after_failed_cancel(engine):

    booking = make_booking(engine)

    with Session(engine) as db:

        with pytest.raises(BookingServiceError):

            cancel_my_booking(
                db,
                make_identity(99),
                booking.booking_id,
            )

        assert not db.in_transaction()

        result = cancel_my_booking(
            db,
            make_identity(1),
            booking.booking_id,
        )

        assert result.status == "canceled"


# 測試 32：取消回傳資料不包含敏感資訊

def test_cancel_response_hides_sensitive_fields(engine):

    booking = make_booking(engine)

    result = cancel_booking(
        engine,
        booking.booking_id,
    )

    data = result.model_dump()

    assert "user_id" not in data

    assert "username" not in data

    assert "password_hash" not in data

    for rental in data["rentals"]:

        assert "unit_id" not in rental

        assert "asset_tag" not in rental

        assert "unit_status" not in rental
