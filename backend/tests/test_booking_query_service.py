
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
    Rental,
    RentalEvent,
    User,
)

from app.schemas.booking import BookingCreate

from app.services import availability_service

from app.services.rental_service import (
    BookingServiceError,
    create_booking,
    get_my_booking,
    list_my_bookings,
)
from app.services.user_service import get_or_create_role

from accounts import SEEDED_ACCOUNTS, account_id, seed_accounts


NOW = datetime(2030, 1, 1, 0, 0)

START = "2030-01-10T10:00:00+08:00"

END = "2030-01-12T10:00:00+08:00"


# 測試資料庫

@pytest.fixture
def engine(tmp_path, monkeypatch):

    database_path = tmp_path / "booking_query.db"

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

        for number in range(1, 11):

            db.add(
                EquipmentUnit(
                    equipment_id=1,
                    asset_tag=f"CAM-{number:03d}",
                    unit_status="available",
                )
            )

        db.commit()

    yield engine

    engine.dispose()


# 建立測試使用者

def make_identity(
    number=1,
    role=UserRole.CUSTOMER,
    is_active=True,
):

    return AuthenticatedUser(
        user_id=account_id(number, role),
        username=f"customer-{number}",
        role=role,
        is_active=is_active,
    )


# 建立測試訂單

def make_booking(engine, number=1, quantity=1):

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


# 讀取個人訂單

def read_bookings(
    engine,
    number=1,
    limit=50,
    offset=0,
):

    with Session(engine) as db:

        return list_my_bookings(
            db,
            make_identity(number),
            limit,
            offset,
        )


# 讀取指定訂單

def read_booking(engine, booking_id, number=1):

    with Session(engine) as db:

        return get_my_booking(
            db,
            make_identity(number),
            booking_id,
        )


# 修改訂單狀態

def set_booking_status(
    engine,
    booking_id,
    booking_status,
):

    with Session(engine) as db:

        booking = db.get(Booking, booking_id)

        booking.status = booking_status

        db.commit()


# 測試 1：新使用者沒有訂單

def test_new_user_has_empty_bookings(engine):

    assert read_bookings(engine) == []


# 測試 2：查詢不會建立使用者

def test_query_does_not_create_user(engine):

    assert read_bookings(engine) == []

    with Session(engine) as db:

        count = db.scalar(
            select(func.count(User.id))
        )

        assert count == SEEDED_ACCOUNTS


# 測試 3：查詢自己的訂單

def test_list_own_booking(engine):

    booking = make_booking(engine)

    results = read_bookings(engine)

    assert len(results) == 1

    assert results[0].booking_id == booking.booking_id

    assert results[0].total_amount == 1200


# 測試 4：只能查詢自己的訂單

def test_list_excludes_other_users(engine):

    first = make_booking(engine, number=1)

    make_booking(engine, number=2)

    results = read_bookings(engine, number=1)

    assert len(results) == 1

    assert results[0].booking_id == first.booking_id


# 測試 5：查詢多筆個人訂單

def test_list_multiple_bookings(engine):

    make_booking(engine)

    make_booking(engine)

    make_booking(engine)

    results = read_bookings(engine)

    assert len(results) == 3


# 測試 6：最新訂單優先

def test_bookings_sorted_newest_first(engine):

    first = make_booking(engine)

    second = make_booking(engine)

    results = read_bookings(engine)

    assert results[0].booking_id == second.booking_id

    assert results[1].booking_id == first.booking_id


# 測試 7：租借項目數量

def test_booking_rental_count(engine):

    make_booking(engine, quantity=3)

    results = read_bookings(engine)

    assert results[0].rental_count == 3

    assert results[0].total_amount == 3600


# 測試 8：分頁限制

def test_booking_limit(engine):

    for _ in range(5):

        make_booking(engine)

    results = read_bookings(engine, limit=2)

    assert len(results) == 2


# 測試 9：分頁位移

def test_booking_offset(engine):

    first = make_booking(engine)

    second = make_booking(engine)

    make_booking(engine)

    results = read_bookings(
        engine,
        limit=2,
        offset=1,
    )

    assert len(results) == 2

    assert results[0].booking_id == second.booking_id

    assert results[1].booking_id == first.booking_id


# 測試 10：超出分頁範圍

def test_offset_beyond_results(engine):

    make_booking(engine)

    results = read_bookings(engine, offset=100)

    assert results == []


# 測試 11：無效分頁參數

@pytest.mark.parametrize(
    "limit, offset",
    [
        (0, 0),
        (-1, 0),
        (101, 0),
        (50, -1),
    ],
)
def test_invalid_pagination(engine, limit, offset):

    with pytest.raises(BookingServiceError) as error:

        read_bookings(
            engine,
            limit=limit,
            offset=offset,
        )

    assert error.value.status_code == 422

    assert error.value.error_code == "invalid_pagination"


# 測試 12：查詢訂單詳細資料

def test_get_booking_detail(engine):

    booking = make_booking(engine)

    result = read_booking(
        engine,
        booking.booking_id,
    )

    assert result.booking_id == booking.booking_id

    assert result.total_amount == 1200

    assert result.status == "pending_payment"

    assert len(result.rentals) == 1


# 測試 13：多件器材明細

def test_get_multiple_rentals(engine):

    booking = make_booking(engine, quantity=3)

    result = read_booking(
        engine,
        booking.booking_id,
    )

    assert len(result.rentals) == 3

    assert all(
        rental.equipment_id == 1
        for rental in result.rentals
    )


# 測試 14：器材名稱及價格

def test_rental_detail_fields(engine):

    booking = make_booking(engine)

    result = read_booking(
        engine,
        booking.booking_id,
    )

    rental = result.rentals[0]

    assert rental.equipment_name == "Camera A"

    assert rental.daily_rate_at_booking == 600

    assert rental.rental_days == 2

    assert rental.rental_amount == 1200


# 測試 15：禁止查詢其他人的訂單

def test_other_user_booking_returns_404(engine):

    booking = make_booking(engine, number=1)

    make_booking(engine, number=2)

    with pytest.raises(BookingServiceError) as error:

        read_booking(
            engine,
            booking.booking_id,
            number=2,
        )

    assert error.value.status_code == 404

    assert error.value.error_code == "booking_not_found"


# 測試 16：不存在的訂單

def test_missing_booking_returns_404(engine):

    make_booking(engine)

    with pytest.raises(BookingServiceError) as error:

        read_booking(engine, 999999)

    assert error.value.status_code == 404

    assert error.value.error_code == "booking_not_found"


# 測試 17：未建立本機帳號的使用者

def test_unknown_user_cannot_read_booking(engine):

    booking = make_booking(engine)

    with pytest.raises(BookingServiceError) as error:

        read_booking(
            engine,
            booking.booking_id,
            number=99,
        )

    assert error.value.status_code == 404


# 測試 18：停用帳號不能查詢

def test_inactive_user_cannot_list(engine):

    make_booking(engine)

    with Session(engine) as db:

        with pytest.raises(BookingServiceError) as error:

            list_my_bookings(
                db,
                make_identity(is_active=False),
            )

        assert error.value.status_code == 403


# 測試 19：停用帳號不能查詢明細

def test_inactive_user_cannot_read_detail(engine):

    booking = make_booking(engine)

    with Session(engine) as db:

        with pytest.raises(BookingServiceError) as error:

            get_my_booking(
                db,
                make_identity(is_active=False),
                booking.booking_id,
            )

        assert error.value.status_code == 403


# 測試 20：已逾期訂單列表

def test_expired_booking_display(engine, monkeypatch):

    make_booking(engine)

    monkeypatch.setattr(
        availability_service,
        "utc_now",
        lambda: NOW + timedelta(minutes=16),
    )

    results = read_bookings(engine)

    assert results[0].status == "expired"


# 測試 21：剛好到付款期限

def test_exact_payment_deadline(engine, monkeypatch):

    make_booking(engine)

    monkeypatch.setattr(
        availability_service,
        "utc_now",
        lambda: NOW + timedelta(minutes=15),
    )

    results = read_bookings(engine)

    assert results[0].status == "expired"


# 測試 22：付款期限尚未到達

def test_before_payment_deadline(engine, monkeypatch):

    make_booking(engine)

    monkeypatch.setattr(
        availability_service,
        "utc_now",
        lambda: NOW + timedelta(minutes=14),
    )

    results = read_bookings(engine)

    assert results[0].status == "pending_payment"


# 測試 23：逾期訂單明細

def test_expired_booking_detail(engine, monkeypatch):

    booking = make_booking(engine)

    monkeypatch.setattr(
        availability_service,
        "utc_now",
        lambda: NOW + timedelta(minutes=16),
    )

    result = read_booking(
        engine,
        booking.booking_id,
    )

    assert result.status == "expired"

    assert result.rentals[0].status == "canceled"


# 測試 24：查詢逾期訂單不修改資料庫

def test_expired_query_is_read_only(engine, monkeypatch):

    booking = make_booking(engine)

    monkeypatch.setattr(
        availability_service,
        "utc_now",
        lambda: NOW + timedelta(minutes=16),
    )

    read_bookings(engine)

    read_booking(engine, booking.booking_id)

    with Session(engine) as db:

        stored_booking = db.get(
            Booking,
            booking.booking_id,
        )

        rental = db.scalar(
            select(Rental).where(
                Rental.booking_id == booking.booking_id
            )
        )

        event_count = db.scalar(
            select(func.count(RentalEvent.event_id))
        )

        assert stored_booking.status == "pending_payment"

        assert rental.status == "pending"

        assert event_count == 0


# 測試 25：其他狀態不會被逾期規則覆蓋

@pytest.mark.parametrize(
    "booking_status",
    [
        "payment_verifying",
        "confirmed",
        "cancel_requested",
        "cancel_rejected",
        "refunding",
        "canceled",
        "completed",
    ],
)
def test_other_statuses_preserved(
    engine,
    monkeypatch,
    booking_status,
):

    booking = make_booking(engine)

    set_booking_status(
        engine,
        booking.booking_id,
        booking_status,
    )

    monkeypatch.setattr(
        availability_service,
        "utc_now",
        lambda: NOW + timedelta(hours=1),
    )

    results = read_bookings(engine)

    assert results[0].status == booking_status


# 測試 26：回傳時間具有 UTC 時區

def test_response_contains_utc_timezone(engine):

    booking = make_booking(engine)

    result = read_booking(
        engine,
        booking.booking_id,
    )

    assert result.created_at.utcoffset() == timedelta(0)

    assert (
        result.payment_deadline_at.utcoffset()
        == timedelta(0)
    )

    assert (
        result.rentals[0].start_at.utcoffset()
        == timedelta(0)
    )

    assert result.rentals[0].start_at.hour == 2


# 測試 27：保留原本租金

def test_original_price_is_preserved(engine):

    booking = make_booking(engine)

    with Session(engine) as db:

        equipment = db.get(Equipment, 1)

        equipment.daily_rate = 999

        db.commit()

    result = read_booking(
        engine,
        booking.booking_id,
    )

    assert result.total_amount == 1200

    assert result.rentals[0].daily_rate_at_booking == 600


# 測試 28：顧客不能取得實體器材資訊

def test_customer_response_hides_unit_information(engine):

    booking = make_booking(engine)

    result = read_booking(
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


# 測試 29：使用者名稱變更不影響訂單歸屬

def test_username_change_preserves_ownership(engine):

    booking = make_booking(engine)

    with Session(engine) as db:
        db.get(User, account_id(1)).username = "new-username"
        db.commit()

    identity = AuthenticatedUser(
        user_id=account_id(1),
        username="new-username",
        role=UserRole.CUSTOMER,
        is_active=True,
    )

    with Session(engine) as db:

        result = get_my_booking(
            db,
            identity,
            booking.booking_id,
        )

        assert result.booking_id == booking.booking_id


# 測試 30：相同名稱但不同身分不能取得訂單

def test_same_username_different_identity_denied(engine):

    booking = make_booking(engine)

    # Usernames are display names and may repeat; only the account ID owns a booking.
    with Session(engine) as db:
        db.get(User, account_id(2)).username = "customer-1"
        db.commit()

    identity = AuthenticatedUser(
        user_id=account_id(2),
        username="customer-1",
        role=UserRole.CUSTOMER,
        is_active=True,
    )

    with Session(engine) as db:

        assert list_my_bookings(db, identity) == []

        with pytest.raises(BookingServiceError) as error:

            get_my_booking(
                db,
                identity,
                booking.booking_id,
            )

        assert error.value.status_code == 404


# 測試 31：其他角色可以查看自己的訂單

@pytest.mark.parametrize(
    "role",
    [
        UserRole.ADMIN,
        UserRole.OWNER,
    ],
)
def test_other_roles_can_read_own_booking(engine, role):

    booking = make_booking(engine)

    with Session(engine) as db:
        db.get(User, account_id(1)).role_id = get_or_create_role(db, role.value).id
        db.commit()

    identity = AuthenticatedUser(
        user_id=account_id(1),
        username="customer-1",
        role=role,
        is_active=True,
    )

    with Session(engine) as db:

        results = list_my_bookings(
            db,
            identity,
        )

        assert len(results) == 1

        result = get_my_booking(
            db,
            identity,
            booking.booking_id,
        )

        assert result.booking_id == booking.booking_id
