
from datetime import datetime, timedelta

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
    rental_service,
)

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

    database_path = (
        tmp_path / "cancel_atomicity.db"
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

def make_identity(number=1):

    return AuthenticatedUser(
        user_id=account_id(number),
        username=f"customer-{number}",
        role=UserRole.CUSTOMER,
        is_active=True,
    )


# 建立包含三台器材的訂單

def make_booking(engine, number=1):

    booking_data = BookingCreate(
        items=[
            {
                "equipment_id": 1,
                "quantity": 3,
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


# 執行取消預約

def cancel_booking(engine, booking_id):

    with Session(engine) as db:

        return cancel_my_booking(
            db,
            make_identity(),
            booking_id,
        )


# 建立付款失敗紀錄

def add_failed_payment(engine, booking_id):

    with Session(engine) as db:

        db.add(
            Payment(
                booking_id=booking_id,
                provider="ecpay",
                merchant_trade_no=f"TEST-{booking_id}",
                amount=3600,
                status="failed",
                created_at=NOW,
            )
        )

        db.commit()


# 取得目前資料庫完整狀態

def database_snapshot(engine):

    with Session(engine) as db:

        bookings = db.scalars(
            select(Booking)
            .order_by(Booking.booking_id)
        ).all()

        rentals = db.scalars(
            select(Rental)
            .order_by(Rental.rental_id)
        ).all()

        events = db.scalars(
            select(RentalEvent)
            .order_by(RentalEvent.event_id)
        ).all()

        payments = db.scalars(
            select(Payment)
            .order_by(Payment.payment_id)
        ).all()

        units = db.scalars(
            select(EquipmentUnit)
            .order_by(EquipmentUnit.unit_id)
        ).all()

        return {
            "bookings": [
                (
                    booking.booking_id,
                    booking.status,
                    booking.total_amount,
                    booking.payment_deadline_at,
                )
                for booking in bookings
            ],

            "rentals": [
                (
                    rental.rental_id,
                    rental.booking_id,
                    rental.unit_id,
                    rental.status,
                    rental.rental_amount,
                )
                for rental in rentals
            ],

            "events": [
                (
                    item.event_id,
                    item.rental_id,
                    item.event_type,
                    item.occurred_at,
                    item.notes,
                )
                for item in events
            ],

            "payments": [
                (
                    payment.payment_id,
                    payment.booking_id,
                    payment.status,
                    payment.amount,
                )
                for payment in payments
            ],

            "units": [
                (
                    unit.unit_id,
                    unit.asset_tag,
                    unit.unit_status,
                )
                for unit in units
            ],
        }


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


# 計算取消事件數量

def count_cancel_events(engine):

    with Session(engine) as db:

        return db.scalar(
            select(func.count(RentalEvent.event_id))
            .where(
                RentalEvent.event_type == "canceled"
            )
        )


# 模擬寫入 RentalEvent 時發生資料庫錯誤

def fail_event_insert(
    mapper,
    connection,
    target,
):

    raise IntegrityError(
        "Simulated rental event insert failure",
        {},
        RuntimeError("Simulated database failure"),
    )


# 測試一：正常取消整筆訂單

def test_normal_cancel_is_atomic(engine):

    booking = make_booking(engine)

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

    assert count_cancel_events(engine) == 3

    assert available_quantity(engine) == 3


# 測試二：事件寫入失敗時完整 Rollback

def test_event_insert_failure_rolls_back(engine):

    booking = make_booking(engine)

    before = database_snapshot(engine)

    event.listen(
        RentalEvent,
        "before_insert",
        fail_event_insert,
    )

    try:

        with pytest.raises(BookingServiceError) as error:

            cancel_booking(
                engine,
                booking.booking_id,
            )

        assert error.value.status_code == 409

        assert error.value.error_code == "booking_conflict"

    finally:

        event.remove(
            RentalEvent,
            "before_insert",
            fail_event_insert,
        )

    after = database_snapshot(engine)

    assert after == before


# 測試三：部分事件寫入後才發生錯誤

def test_partial_event_insert_rolls_back(engine):

    booking = make_booking(engine)

    before = database_snapshot(engine)

    inserted = []

    def fail_second_event(
        mapper,
        connection,
        target,
    ):

        if inserted:

            raise IntegrityError(
                "Simulated partial insert failure",
                {},
                RuntimeError("Second event failed"),
            )

    def record_insert(
        mapper,
        connection,
        target,
    ):

        inserted.append(target.rental_id)

    # 關閉此 Mapper 的批次寫入，
    # 確保第一筆事件已執行 INSERT，
    # 第二筆才觸發錯誤。

    mapper = RentalEvent.__mapper__

    original_batch = mapper.batch

    mapper.batch = False

    event.listen(
        RentalEvent,
        "before_insert",
        fail_second_event,
    )

    event.listen(
        RentalEvent,
        "after_insert",
        record_insert,
    )

    try:

        with pytest.raises(BookingServiceError):

            cancel_booking(
                engine,
                booking.booking_id,
            )

    finally:

        event.remove(
            RentalEvent,
            "before_insert",
            fail_second_event,
        )

        event.remove(
            RentalEvent,
            "after_insert",
            record_insert,
        )

        mapper.batch = original_batch

    assert len(inserted) == 1

    assert database_snapshot(engine) == before

    assert count_cancel_events(engine) == 0


# 測試四：取消失敗不得釋放庫存

def test_failed_cancel_preserves_inventory(engine):

    booking = make_booking(engine)

    assert available_quantity(engine) == 0

    event.listen(
        RentalEvent,
        "before_insert",
        fail_event_insert,
    )

    try:

        with pytest.raises(BookingServiceError):

            cancel_booking(
                engine,
                booking.booking_id,
            )

    finally:

        event.remove(
            RentalEvent,
            "before_insert",
            fail_event_insert,
        )

    assert available_quantity(engine) == 0

    with pytest.raises(BookingServiceError) as error:

        make_booking(
            engine,
            number=2,
        )

    assert error.value.error_code == (
        "insufficient_inventory"
    )


# 測試五：取消失敗不得影響付款紀錄

def test_failed_cancel_preserves_payment(engine):

    booking = make_booking(engine)

    add_failed_payment(
        engine,
        booking.booking_id,
    )

    before = database_snapshot(engine)

    event.listen(
        RentalEvent,
        "before_insert",
        fail_event_insert,
    )

    try:

        with pytest.raises(BookingServiceError):

            cancel_booking(
                engine,
                booking.booking_id,
            )

    finally:

        event.remove(
            RentalEvent,
            "before_insert",
            fail_event_insert,
        )

    assert database_snapshot(engine) == before


# 測試六：取消失敗後可以重新取消

def test_cancel_can_retry_after_rollback(engine):

    booking = make_booking(engine)

    event.listen(
        RentalEvent,
        "before_insert",
        fail_event_insert,
    )

    try:

        with pytest.raises(BookingServiceError):

            cancel_booking(
                engine,
                booking.booking_id,
            )

    finally:

        event.remove(
            RentalEvent,
            "before_insert",
            fail_event_insert,
        )

    result = cancel_booking(
        engine,
        booking.booking_id,
    )

    assert result.status == "canceled"

    assert count_cancel_events(engine) == 3

    assert available_quantity(engine) == 3


# 測試七：Rollback 後同一個 Session 可以繼續使用

def test_session_reusable_after_rollback(engine):

    booking = make_booking(engine)

    with Session(engine) as db:

        event.listen(
            RentalEvent,
            "before_insert",
            fail_event_insert,
        )

        try:

            with pytest.raises(BookingServiceError):

                cancel_my_booking(
                    db,
                    make_identity(),
                    booking.booking_id,
                )

        finally:

            event.remove(
                RentalEvent,
                "before_insert",
                fail_event_insert,
            )

        assert not db.in_transaction()

        result = cancel_my_booking(
            db,
            make_identity(),
            booking.booking_id,
        )

        assert result.status == "canceled"

    assert count_cancel_events(engine) == 3


# 測試八：資料已 Flush，但建立回傳資料時失敗

def test_response_build_failure_rolls_back(
    engine,
    monkeypatch,
):

    booking = make_booking(engine)

    before = database_snapshot(engine)

    def fail_build_detail(*args, **kwargs):

        raise RuntimeError(
            "Simulated response building failure"
        )

    monkeypatch.setattr(
        rental_service,
        "build_booking_detail",
        fail_build_detail,
    )

    with pytest.raises(
        RuntimeError,
        match="Simulated response building failure",
    ):

        cancel_booking(
            engine,
            booking.booking_id,
        )

    assert database_snapshot(engine) == before


# 測試九：Commit 前發生錯誤

def test_commit_failure_rolls_back(engine):

    booking = make_booking(engine)

    before = database_snapshot(engine)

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

                cancel_my_booking(
                    db,
                    make_identity(),
                    booking.booking_id,
                )

        finally:

            event.remove(
                db,
                "before_commit",
                fail_commit,
            )

        assert not db.in_transaction()

    assert database_snapshot(engine) == before


# 測試十：逾期取消失敗時完整 Rollback

def test_expired_cancel_failure_rolls_back(
    engine,
    monkeypatch,
):

    booking = make_booking(engine)

    monkeypatch.setattr(
        availability_service,
        "utc_now",
        lambda: NOW + timedelta(minutes=16),
    )

    before = database_snapshot(engine)

    event.listen(
        RentalEvent,
        "before_insert",
        fail_event_insert,
    )

    try:

        with pytest.raises(BookingServiceError):

            cancel_booking(
                engine,
                booking.booking_id,
            )

    finally:

        event.remove(
            RentalEvent,
            "before_insert",
            fail_event_insert,
        )

    assert database_snapshot(engine) == before


# 測試十一：已確認訂單取消申請失敗

def test_confirmed_cancel_request_rolls_back(
    engine,
    monkeypatch,
):

    booking = make_booking(engine)

    with Session(engine) as db:

        stored_booking = db.get(
            Booking,
            booking.booking_id,
        )

        stored_booking.status = "confirmed"

        rentals = db.scalars(
            select(Rental).where(
                Rental.booking_id == booking.booking_id
            )
        ).all()

        for rental in rentals:

            rental.status = "confirmed"

        db.commit()

    before = database_snapshot(engine)

    def fail_build_detail(*args, **kwargs):

        raise RuntimeError(
            "Simulated confirmed cancellation failure"
        )

    monkeypatch.setattr(
        rental_service,
        "build_booking_detail",
        fail_build_detail,
    )

    with pytest.raises(RuntimeError):

        cancel_booking(
            engine,
            booking.booking_id,
        )

    assert database_snapshot(engine) == before

    assert available_quantity(engine) == 0


# 測試十二：重複取消不得產生重複事件

def test_repeated_cancel_has_no_duplicate_events(engine):

    booking = make_booking(engine)

    for _ in range(3):

        result = cancel_booking(
            engine,
            booking.booking_id,
        )

        assert result.status == "canceled"

    assert count_cancel_events(engine) == 3

    assert available_quantity(engine) == 3
