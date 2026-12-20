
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
    list_admin_bookings,
    get_admin_booking,
)

from accounts import SEEDED_ACCOUNTS, account_id, seed_accounts


NOW = datetime(2030, 1, 1, 0, 0)

START = "2030-01-10T10:00:00+08:00"

END = "2030-01-12T10:00:00+08:00"


# 建立測試資料庫

@pytest.fixture
def engine(tmp_path, monkeypatch):

    database_path = tmp_path / "admin_booking.db"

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

    finally:

        engine.dispose()


# 建立測試身分

def make_identity(
    number=1,
    role=UserRole.CUSTOMER,
    permissions=None,
    is_active=True,
):

    return AuthenticatedUser(
        user_id=account_id(number, role),
        username=f"customer-{number}",
        role=role,
        permissions=frozenset(
            permissions or []
        ),
        is_active=is_active,
    )


def make_admin():

    return make_identity(
        number=100,
        role=UserRole.ADMIN,
        permissions=["view_rentals"],
    )


def make_owner():

    return make_identity(
        number=200,
        role=UserRole.OWNER,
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


# 管理員查詢訂單列表

def read_bookings(
    engine,
    identity=None,
    **kwargs,
):

    if identity is None:

        identity = make_admin()

    with Session(engine) as db:

        return list_admin_bookings(
            db,
            identity,
            **kwargs,
        )


# 管理員查詢訂單明細

def read_booking(
    engine,
    booking_id,
    identity=None,
):

    if identity is None:

        identity = make_admin()

    with Session(engine) as db:

        return get_admin_booking(
            db,
            identity,
            booking_id,
        )


# 修改測試訂單狀態

def set_status(
    engine,
    booking_id,
    booking_status,
):

    with Session(engine) as db:

        booking = db.get(
            Booking,
            booking_id,
        )

        booking.status = booking_status

        db.commit()


# 測試 1：沒有訂單時回傳空列表

def test_empty_admin_bookings(engine):

    assert read_bookings(engine) == []


# 測試 2：管理員可以查詢所有顧客

def test_admin_lists_all_customers(engine):

    first = make_booking(engine, number=1)

    second = make_booking(engine, number=2)

    results = read_bookings(engine)

    assert len(results) == 2

    assert {
        item.booking_id
        for item in results
    } == {
        first.booking_id,
        second.booking_id,
    }


# 測試 3：Owner 可以查詢所有訂單

def test_owner_can_list_bookings(engine):

    make_booking(engine)

    results = read_bookings(
        engine,
        identity=make_owner(),
    )

    assert len(results) == 1


# 測試 4：Owner 可以查詢明細

def test_owner_can_read_detail(engine):

    booking = make_booking(engine)

    result = read_booking(
        engine,
        booking.booking_id,
        identity=make_owner(),
    )

    assert result.booking_id == booking.booking_id


# 測試 5：顧客不能查看管理員列表

def test_customer_cannot_list_admin_bookings(engine):

    make_booking(engine)

    with pytest.raises(BookingServiceError) as error:

        read_bookings(
            engine,
            identity=make_identity(),
        )

    assert error.value.status_code == 403

    assert error.value.error_code == "permission_denied"


# 測試 6：顧客不能查看管理員明細

def test_customer_cannot_read_admin_detail(engine):

    booking = make_booking(engine)

    with pytest.raises(BookingServiceError) as error:

        read_booking(
            engine,
            booking.booking_id,
            identity=make_identity(),
        )

    assert error.value.status_code == 403


# 測試 7：Admin 缺少權限

def test_admin_without_permission_denied(engine):

    identity = make_identity(
        role=UserRole.ADMIN,
    )

    with pytest.raises(BookingServiceError) as error:

        read_bookings(
            engine,
            identity=identity,
        )

    assert error.value.status_code == 403


# 測試 8：其他權限不能取代 view_rentals

def test_unrelated_permission_denied(engine):

    identity = make_identity(
        role=UserRole.ADMIN,
        permissions=["manage_equipment"],
    )

    with pytest.raises(BookingServiceError) as error:

        read_bookings(
            engine,
            identity=identity,
        )

    assert error.value.status_code == 403


# 測試 9：顧客即使帶有權限仍然拒絕

def test_customer_with_permission_denied(engine):

    identity = make_identity(
        role=UserRole.CUSTOMER,
        permissions=["view_rentals"],
    )

    with pytest.raises(BookingServiceError) as error:

        read_bookings(
            engine,
            identity=identity,
        )

    assert error.value.status_code == 403


# 測試 10：停用帳號不能查詢

@pytest.mark.parametrize(
    "role",
    [
        UserRole.ADMIN,
        UserRole.OWNER,
    ],
)
def test_inactive_account_denied(engine, role):

    identity = make_identity(
        role=role,
        permissions=["view_rentals"],
        is_active=False,
    )

    with pytest.raises(BookingServiceError) as error:

        read_bookings(
            engine,
            identity=identity,
        )

    assert error.value.status_code == 403

    assert error.value.error_code == "account_inactive"


# 測試 11：管理員列表包含顧客資料

def test_admin_summary_contains_customer(engine):

    booking = make_booking(
        engine,
        number=3,
    )

    results = read_bookings(engine)

    assert results[0].booking_id == booking.booking_id

    assert results[0].username == "customer-3"

    assert results[0].user_id > 0


# 測試 12：租借項目數量正確

def test_admin_summary_rental_count(engine):

    make_booking(
        engine,
        quantity=3,
    )

    results = read_bookings(engine)

    assert results[0].rental_count == 3

    assert results[0].total_amount == 3600


# 測試 13：最新訂單優先

def test_admin_bookings_sorted(engine):

    first = make_booking(engine)

    second = make_booking(engine)

    results = read_bookings(engine)

    assert results[0].booking_id == second.booking_id

    assert results[1].booking_id == first.booking_id


# 測試 14：限制回傳筆數

def test_admin_limit(engine):

    for _ in range(5):

        make_booking(engine)

    results = read_bookings(
        engine,
        limit=2,
    )

    assert len(results) == 2


# 測試 15：分頁位移

def test_admin_offset(engine):

    first = make_booking(engine)

    second = make_booking(engine)

    make_booking(engine)

    results = read_bookings(
        engine,
        limit=2,
        offset=1,
    )

    assert [
        item.booking_id
        for item in results
    ] == [
        second.booking_id,
        first.booking_id,
    ]


# 測試 16：超出分頁範圍

def test_admin_offset_beyond_results(engine):

    make_booking(engine)

    assert read_bookings(
        engine,
        offset=100,
    ) == []


# 測試 17：不合法分頁參數

@pytest.mark.parametrize(
    "limit, offset",
    [
        (0, 0),
        (-1, 0),
        (101, 0),
        (50, -1),
        (50, 2**63),
    ],
)
def test_invalid_admin_pagination(
    engine,
    limit,
    offset,
):

    with pytest.raises(BookingServiceError) as error:

        read_bookings(
            engine,
            limit=limit,
            offset=offset,
        )

    assert error.value.status_code == 422

    assert error.value.error_code == "invalid_pagination"


# 測試 18：依照顧客名稱搜尋

def test_search_by_username(engine):

    first = make_booking(engine, number=1)

    make_booking(engine, number=2)

    results = read_bookings(
        engine,
        keyword="customer-1",
    )

    assert len(results) == 1

    assert results[0].booking_id == first.booking_id


# 測試 19：依照訂單編號搜尋

def test_search_by_booking_number(engine):

    first = make_booking(engine)

    make_booking(engine)

    results = read_bookings(
        engine,
        keyword=first.booking_number,
    )

    assert len(results) == 1

    assert results[0].booking_id == first.booking_id


# 測試 20：搜尋部分名稱

def test_partial_keyword_search(engine):

    make_booking(engine, number=1)

    make_booking(engine, number=2)

    results = read_bookings(
        engine,
        keyword="customer-",
    )

    assert len(results) == 2


# 測試 21：搜尋時忽略前後空白

def test_keyword_trimmed(engine):

    make_booking(engine)

    results = read_bookings(
        engine,
        keyword="  customer-1  ",
    )

    assert len(results) == 1


# 測試 22：搜尋不到訂單

def test_keyword_no_results(engine):

    make_booking(engine)

    assert read_bookings(
        engine,
        keyword="not-found-customer",
    ) == []


# 測試 23：空白關鍵字不限制結果

def test_blank_keyword(engine):

    make_booking(engine)

    results = read_bookings(
        engine,
        keyword="   ",
    )

    assert len(results) == 1


# 測試 24：搜尋關鍵字過長

def test_keyword_too_long(engine):

    with pytest.raises(BookingServiceError) as error:

        read_bookings(
            engine,
            keyword="a" * 101,
        )

    assert error.value.status_code == 422

    assert error.value.error_code == "invalid_keyword"


# 測試 25：SQL LIKE 特殊字元

@pytest.mark.parametrize(
    "keyword",
    [
        "%",
        "_",
    ],
)
def test_search_escapes_wildcards(engine, keyword):

    make_booking(engine)

    results = read_bookings(
        engine,
        keyword=keyword,
    )

    assert results == []


# 測試 26：SQL Injection 字串

def test_search_sql_injection_string(engine):

    make_booking(engine)

    results = read_bookings(
        engine,
        keyword="' OR 1=1 --",
    )

    assert results == []


# 測試 27：依照訂單狀態篩選

@pytest.mark.parametrize(
    "booking_status",
    [
        "pending_payment",
        "payment_verifying",
        "confirmed",
        "cancel_requested",
        "cancel_rejected",
        "refunding",
        "canceled",
        "expired",
        "completed",
    ],
)
def test_filter_booking_status(
    engine,
    booking_status,
):

    booking = make_booking(engine)

    set_status(
        engine,
        booking.booking_id,
        booking_status,
    )

    results = read_bookings(
        engine,
        booking_status=booking_status,
    )

    assert len(results) == 1

    assert results[0].status == booking_status


# 測試 28：不合法的訂單狀態

def test_invalid_booking_status(engine):

    with pytest.raises(BookingServiceError) as error:

        read_bookings(
            engine,
            booking_status="unknown_status",
        )

    assert error.value.status_code == 422

    assert error.value.error_code == (
        "invalid_booking_status"
    )


# 測試 29：狀態與關鍵字合併篩選

def test_combined_status_keyword_filter(engine):

    first = make_booking(engine, number=1)

    second = make_booking(engine, number=2)

    set_status(
        engine,
        first.booking_id,
        "confirmed",
    )

    set_status(
        engine,
        second.booking_id,
        "confirmed",
    )

    results = read_bookings(
        engine,
        booking_status="confirmed",
        keyword="customer-2",
    )

    assert len(results) == 1

    assert results[0].booking_id == second.booking_id


# 測試 30：逾期訂單出現在 expired 列表

def test_expired_pending_filter(engine, monkeypatch):

    booking = make_booking(engine)

    monkeypatch.setattr(
        availability_service,
        "utc_now",
        lambda: NOW + timedelta(minutes=16),
    )

    results = read_bookings(
        engine,
        booking_status="expired",
    )

    assert len(results) == 1

    assert results[0].booking_id == booking.booking_id

    assert results[0].status == "expired"


# 測試 31：逾期訂單不出現在等待付款列表

def test_expired_excluded_from_pending(
    engine,
    monkeypatch,
):

    make_booking(engine)

    monkeypatch.setattr(
        availability_service,
        "utc_now",
        lambda: NOW + timedelta(minutes=16),
    )

    results = read_bookings(
        engine,
        booking_status="pending_payment",
    )

    assert results == []


# 測試 32：剛好到付款期限

def test_exact_deadline_filter(engine, monkeypatch):

    make_booking(engine)

    monkeypatch.setattr(
        availability_service,
        "utc_now",
        lambda: NOW + timedelta(minutes=15),
    )

    results = read_bookings(
        engine,
        booking_status="expired",
    )

    assert len(results) == 1


# 測試 33：管理員訂單明細

def test_admin_booking_detail(engine):

    booking = make_booking(engine)

    result = read_booking(
        engine,
        booking.booking_id,
    )

    assert result.booking_id == booking.booking_id

    assert result.username == "customer-1"

    assert result.total_amount == 1200

    assert len(result.rentals) == 1


# 測試 34：實體器材編號

def test_admin_detail_contains_asset_tag(engine):

    booking = make_booking(engine)

    result = read_booking(
        engine,
        booking.booking_id,
    )

    rental = result.rentals[0]

    assert rental.unit_id > 0

    assert rental.asset_tag == "CAM-001"

    assert rental.unit_status == "available"


# 測試 35：多件實體器材不得重複

def test_admin_detail_distinct_units(engine):

    booking = make_booking(
        engine,
        quantity=3,
    )

    result = read_booking(
        engine,
        booking.booking_id,
    )

    assert len(result.rentals) == 3

    assert len({
        rental.unit_id
        for rental in result.rentals
    }) == 3

    assert {
        rental.asset_tag
        for rental in result.rentals
    } == {
        "CAM-001",
        "CAM-002",
        "CAM-003",
    }


# 測試 36：不存在的訂單

def test_admin_missing_booking(engine):

    with pytest.raises(BookingServiceError) as error:

        read_booking(
            engine,
            999999,
        )

    assert error.value.status_code == 404

    assert error.value.error_code == "booking_not_found"


# 測試 37：逾期訂單明細

def test_admin_expired_detail(engine, monkeypatch):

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


# 測試 38：管理員查詢不修改資料庫

def test_admin_query_is_read_only(engine, monkeypatch):

    booking = make_booking(engine)

    monkeypatch.setattr(
        availability_service,
        "utc_now",
        lambda: NOW + timedelta(minutes=16),
    )

    read_bookings(engine)

    read_booking(
        engine,
        booking.booking_id,
    )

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

        user_count = db.scalar(
            select(func.count(User.id))
        )

        assert stored_booking.status == "pending_payment"

        assert rental.status == "pending"

        assert event_count == 0

        assert user_count == SEEDED_ACCOUNTS


# 測試 39：不回傳敏感資料

def test_admin_response_hides_credentials(engine):

    booking = make_booking(engine)

    summary = read_bookings(engine)[0].model_dump()

    detail = read_booking(
        engine,
        booking.booking_id,
    ).model_dump()

    for data in (summary, detail):

        assert "password_hash" not in data

        assert "token" not in data

        assert "permissions" not in data


# 測試 40：時間格式使用 UTC

def test_admin_response_uses_utc(engine):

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


# 測試 41：保留歷史租金

def test_admin_preserves_original_price(engine):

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
