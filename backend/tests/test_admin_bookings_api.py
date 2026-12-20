
from datetime import datetime, timedelta

import pytest

from fastapi.testclient import TestClient

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.main import app

from app.database import (
    Base,
    make_engine,
    get_db,
)

from app.auth.provider import (
    AuthProvider,
    get_auth_provider,
    UnavailableAuthProvider,
)

from app.auth.schemas import (
    AuthenticatedUser,
    UserRole,
)

from app.models import (
    Booking,
    Equipment,
    EquipmentUnit,
    Payment,
    Rental,
    RentalEvent,
    User,
)

from app.services import availability_service

from accounts import SEEDED_ACCOUNTS, account_id, seed_accounts


NOW = datetime(2030, 1, 1, 0, 0)

START = "2030-01-10T10:00:00+08:00"

END = "2030-01-12T10:00:00+08:00"

BASE_URL = "/api/v1/admin/bookings"

CUSTOMER_URL = "/api/v1/bookings"


# 建立測試使用者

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


# 測試專用身分驗證服務

class MockAuthProvider(AuthProvider):

    def __init__(self, identity):

        self.identity = identity

    def authenticate(self, request):

        return self.identity


# 建立測試資料庫及 API Client

@pytest.fixture
def api(tmp_path, monkeypatch):

    database_path = tmp_path / "admin_bookings_api.db"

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

    provider = MockAuthProvider(
        make_admin()
    )

    def override_get_db():

        with Session(engine) as db:

            yield db

    original_overrides = (
        app.dependency_overrides.copy()
    )

    app.dependency_overrides[get_db] = (
        override_get_db
    )

    app.dependency_overrides[get_auth_provider] = (
        lambda: provider
    )

    try:

        with TestClient(app) as client:

            yield client, provider, engine

    finally:

        app.dependency_overrides.clear()

        app.dependency_overrides.update(
            original_overrides
        )

        engine.dispose()


# 透過顧客 API 建立訂單

def create_booking(
    client,
    provider,
    number=1,
    quantity=1,
):

    original_identity = provider.identity

    provider.identity = make_identity(number)

    try:

        response = client.post(
            CUSTOMER_URL,
            json={
                "items": [
                    {
                        "equipment_id": 1,
                        "quantity": quantity,
                        "start_at": START,
                        "end_at": END,
                    }
                ]
            },
        )

        assert response.status_code == 201

        return response.json()

    finally:

        provider.identity = original_identity


# 驗證共用錯誤格式

def assert_error(
    response,
    status_code,
    error_code=None,
):

    assert response.status_code == status_code

    data = response.json()

    assert set(data) == {
        "error_code",
        "message",
        "details",
    }

    if error_code is not None:

        assert data["error_code"] == error_code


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


# 管理員列表測試

@pytest.mark.contract
def test_empty_admin_bookings(api):

    client, _, _ = api

    response = client.get(BASE_URL)

    assert response.status_code == 200

    assert response.json() == []


@pytest.mark.contract
def test_admin_summary_fields(api):

    client, provider, _ = api

    booking = create_booking(
        client,
        provider,
    )

    response = client.get(BASE_URL)

    assert response.status_code == 200

    data = response.json()[0]

    assert set(data) == {
        "booking_id",
        "booking_number",
        "user_id",
        "username",
        "total_amount",
        "status",
        "payment_deadline_at",
        "created_at",
        "rental_count",
    }

    assert data["booking_id"] == booking["booking_id"]

    assert data["username"] == "customer-1"

    assert data["rental_count"] == 1


def test_admin_lists_multiple_customers(api):

    client, provider, _ = api

    first = create_booking(
        client,
        provider,
        number=1,
    )

    second = create_booking(
        client,
        provider,
        number=2,
    )

    response = client.get(BASE_URL)

    assert response.status_code == 200

    assert {
        item["booking_id"]
        for item in response.json()
    } == {
        first["booking_id"],
        second["booking_id"],
    }


def test_admin_list_sorted(api):

    client, provider, _ = api

    first = create_booking(
        client,
        provider,
    )

    second = create_booking(
        client,
        provider,
    )

    response = client.get(BASE_URL)

    assert response.status_code == 200

    data = response.json()

    assert data[0]["booking_id"] == second["booking_id"]

    assert data[1]["booking_id"] == first["booking_id"]


def test_admin_list_pagination(api):

    client, provider, _ = api

    first = create_booking(
        client,
        provider,
    )

    create_booking(
        client,
        provider,
    )

    response = client.get(
        BASE_URL,
        params={
            "limit": 1,
            "offset": 1,
        },
    )

    assert response.status_code == 200

    data = response.json()

    assert len(data) == 1

    assert data[0]["booking_id"] == first["booking_id"]


def test_offset_beyond_results(api):

    client, provider, _ = api

    create_booking(
        client,
        provider,
    )

    response = client.get(
        BASE_URL,
        params={"offset": 100},
    )

    assert response.status_code == 200

    assert response.json() == []


# 搜尋及狀態篩選

def test_search_by_username(api):

    client, provider, _ = api

    first = create_booking(
        client,
        provider,
        number=1,
    )

    create_booking(
        client,
        provider,
        number=2,
    )

    response = client.get(
        BASE_URL,
        params={"keyword": "customer-1"},
    )

    assert response.status_code == 200

    data = response.json()

    assert len(data) == 1

    assert data[0]["booking_id"] == first["booking_id"]


def test_search_by_booking_number(api):

    client, provider, _ = api

    booking = create_booking(
        client,
        provider,
    )

    create_booking(
        client,
        provider,
    )

    response = client.get(
        BASE_URL,
        params={
            "keyword": booking["booking_number"]
        },
    )

    assert response.status_code == 200

    data = response.json()

    assert len(data) == 1

    assert data[0]["booking_id"] == booking["booking_id"]


def test_search_without_results(api):

    client, provider, _ = api

    create_booking(
        client,
        provider,
    )

    response = client.get(
        BASE_URL,
        params={"keyword": "unknown-customer"},
    )

    assert response.status_code == 200

    assert response.json() == []


@pytest.mark.security
@pytest.mark.parametrize(
    "keyword",
    [
        "%",
        "_",
        "' OR 1=1 --",
    ],
)
def test_search_special_characters(api, keyword):

    client, provider, _ = api

    create_booking(
        client,
        provider,
    )

    response = client.get(
        BASE_URL,
        params={"keyword": keyword},
    )

    assert response.status_code == 200

    assert response.json() == []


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
    api,
    booking_status,
):

    client, provider, engine = api

    booking = create_booking(
        client,
        provider,
    )

    set_status(
        engine,
        booking["booking_id"],
        booking_status,
    )

    response = client.get(
        BASE_URL,
        params={
            "booking_status": booking_status
        },
    )

    assert response.status_code == 200

    data = response.json()

    assert len(data) == 1

    assert data[0]["status"] == booking_status


def test_combined_filter(api):

    client, provider, engine = api

    first = create_booking(
        client,
        provider,
        number=1,
    )

    second = create_booking(
        client,
        provider,
        number=2,
    )

    for booking in (first, second):

        set_status(
            engine,
            booking["booking_id"],
            "confirmed",
            "confirmed",
        )

    response = client.get(
        BASE_URL,
        params={
            "booking_status": "confirmed",
            "keyword": "customer-2",
        },
    )

    assert response.status_code == 200

    data = response.json()

    assert len(data) == 1

    assert data[0]["booking_id"] == second["booking_id"]


def test_expired_booking_filter(api, monkeypatch):

    client, provider, _ = api

    booking = create_booking(
        client,
        provider,
    )

    monkeypatch.setattr(
        availability_service,
        "utc_now",
        lambda: NOW + timedelta(minutes=16),
    )

    response = client.get(
        BASE_URL,
        params={"booking_status": "expired"},
    )

    assert response.status_code == 200

    data = response.json()

    assert len(data) == 1

    assert data[0]["booking_id"] == booking["booking_id"]

    assert data[0]["status"] == "expired"


def test_expired_excluded_from_pending(
    api,
    monkeypatch,
):

    client, provider, _ = api

    create_booking(
        client,
        provider,
    )

    monkeypatch.setattr(
        availability_service,
        "utc_now",
        lambda: NOW + timedelta(minutes=15),
    )

    response = client.get(
        BASE_URL,
        params={
            "booking_status": "pending_payment"
        },
    )

    assert response.status_code == 200

    assert response.json() == []


# 不合法查詢參數

@pytest.mark.contract
@pytest.mark.parametrize(
    "params",
    [
        {"limit": 0},
        {"limit": -1},
        {"limit": 101},
        {"limit": "invalid"},
        {"offset": -1},
        {"offset": 2**63},
        {"offset": "invalid"},
        {"keyword": "a" * 101},
        {"booking_status": "a" * 41},
    ],
)
def test_invalid_query_parameters(api, params):

    client, _, _ = api

    response = client.get(
        BASE_URL,
        params=params,
    )

    assert_error(
        response,
        422,
        "validation_error",
    )


def test_unknown_booking_status(api):

    client, _, _ = api

    response = client.get(
        BASE_URL,
        params={
            "booking_status": "unknown_status"
        },
    )

    assert_error(
        response,
        422,
        "invalid_booking_status",
    )


# 管理員訂單明細

@pytest.mark.contract
def test_admin_detail_response_fields(api):

    client, provider, _ = api

    booking = create_booking(
        client,
        provider,
    )

    booking_id = booking["booking_id"]

    response = client.get(
        f"{BASE_URL}/{booking_id}"
    )

    assert response.status_code == 200

    data = response.json()

    assert set(data) == {
        "booking_id",
        "booking_number",
        "user_id",
        "username",
        "total_amount",
        "status",
        "payment_deadline_at",
        "created_at",
        "rentals",
    }

    assert set(data["rentals"][0]) == {
        "rental_id",
        "equipment_id",
        "equipment_name",
        "daily_rate_at_booking",
        "start_at",
        "end_at",
        "rental_days",
        "rental_hours",
        "rental_amount",
        "status",
        "unit_id",
        "asset_tag",
        "unit_status",
    }


def test_admin_detail_contains_asset_tag(api):

    client, provider, _ = api

    booking = create_booking(
        client,
        provider,
    )

    booking_id = booking["booking_id"]

    response = client.get(
        f"{BASE_URL}/{booking_id}"
    )

    assert response.status_code == 200

    rental = response.json()["rentals"][0]

    assert rental["unit_id"] > 0

    assert rental["asset_tag"] == "CAM-001"

    assert rental["unit_status"] == "available"


def test_admin_detail_multiple_units(api):

    client, provider, _ = api

    booking = create_booking(
        client,
        provider,
        quantity=3,
    )

    booking_id = booking["booking_id"]

    response = client.get(
        f"{BASE_URL}/{booking_id}"
    )

    assert response.status_code == 200

    rentals = response.json()["rentals"]

    assert len(rentals) == 3

    assert len({
        rental["unit_id"]
        for rental in rentals
    }) == 3

    assert {
        rental["asset_tag"]
        for rental in rentals
    } == {
        "CAM-001",
        "CAM-002",
        "CAM-003",
    }


def test_missing_booking(api):

    client, _, _ = api

    response = client.get(
        f"{BASE_URL}/999999"
    )

    assert_error(
        response,
        404,
        "booking_not_found",
    )


@pytest.mark.parametrize(
    "booking_id",
    [
        0,
        -1,
        "invalid",
        2**63,
    ],
)
def test_invalid_booking_id(api, booking_id):

    client, _, _ = api

    response = client.get(
        f"{BASE_URL}/{booking_id}"
    )

    assert_error(
        response,
        422,
        "validation_error",
    )


def test_expired_booking_detail(api, monkeypatch):

    client, provider, _ = api

    booking = create_booking(
        client,
        provider,
    )

    monkeypatch.setattr(
        availability_service,
        "utc_now",
        lambda: NOW + timedelta(minutes=16),
    )

    booking_id = booking["booking_id"]

    response = client.get(
        f"{BASE_URL}/{booking_id}"
    )

    assert response.status_code == 200

    data = response.json()

    assert data["status"] == "expired"

    assert data["rentals"][0]["status"] == "canceled"


# 權限測試

@pytest.mark.security
@pytest.mark.parametrize(
    "detail",
    [False, True],
)
def test_admin_with_permission_allowed(api, detail):

    client, provider, _ = api

    booking = create_booking(
        client,
        provider,
    )

    provider.identity = make_admin()

    path = BASE_URL

    if detail:

        path += f"/{booking['booking_id']}"

    response = client.get(path)

    assert response.status_code == 200


@pytest.mark.security
@pytest.mark.parametrize(
    "detail",
    [False, True],
)
def test_owner_allowed(api, detail):

    client, provider, _ = api

    booking = create_booking(
        client,
        provider,
    )

    provider.identity = make_owner()

    path = BASE_URL

    if detail:

        path += f"/{booking['booking_id']}"

    response = client.get(path)

    assert response.status_code == 200


@pytest.mark.security
@pytest.mark.parametrize(
    "role, permissions",
    [
        (UserRole.CUSTOMER, []),
        (UserRole.CUSTOMER, ["view_rentals"]),
        (UserRole.ADMIN, []),
        (UserRole.ADMIN, ["manage_equipment"]),
    ],
)
@pytest.mark.parametrize(
    "detail",
    [False, True],
)
def test_insufficient_permission(
    api,
    role,
    permissions,
    detail,
):

    client, provider, _ = api

    booking = create_booking(
        client,
        provider,
    )

    provider.identity = make_identity(
        number=100,
        role=role,
        permissions=permissions,
    )

    path = BASE_URL

    if detail:

        path += f"/{booking['booking_id']}"

    response = client.get(path)

    assert_error(response, 403)


@pytest.mark.security
@pytest.mark.parametrize(
    "role",
    [
        UserRole.ADMIN,
        UserRole.OWNER,
    ],
)
@pytest.mark.parametrize(
    "path",
    [
        BASE_URL,
        f"{BASE_URL}/1",
    ],
)
def test_inactive_account(api, role, path):

    client, provider, _ = api

    provider.identity = make_identity(
        role=role,
        permissions=["view_rentals"],
        is_active=False,
    )

    response = client.get(path)

    assert_error(response, 403)


@pytest.mark.security
@pytest.mark.parametrize(
    "path",
    [
        BASE_URL,
        f"{BASE_URL}/1",
    ],
)
def test_unauthenticated_request(api, path):

    client, provider, _ = api

    provider.identity = None

    response = client.get(path)

    assert_error(response, 401)


@pytest.mark.security
@pytest.mark.parametrize(
    "path",
    [
        BASE_URL,
        f"{BASE_URL}/1",
    ],
)
def test_authentication_unavailable(api, path):

    client, _, _ = api

    app.dependency_overrides[get_auth_provider] = (
        lambda: UnavailableAuthProvider()
    )

    response = client.get(path)

    assert_error(
        response,
        503,
        "authentication_unavailable",
    )


@pytest.mark.security
@pytest.mark.parametrize(
    "path",
    [
        BASE_URL,
        f"{BASE_URL}/1",
    ],
)
def test_fake_headers_cannot_bypass_auth(api, path):

    client, _, _ = api

    app.dependency_overrides.pop(
        get_auth_provider,
        None,
    )

    response = client.get(
        path,
        headers={
            "X-User-Id": "1",
            "X-Role": "Owner",
            "X-Username": "fake-owner",
        },
    )

    assert_error(
        response,
        503,
        "authentication_unavailable",
    )


# 資料保護測試

@pytest.mark.security
def test_admin_response_hides_credentials(api):

    client, provider, _ = api

    booking = create_booking(
        client,
        provider,
    )

    booking_id = booking["booking_id"]

    list_response = client.get(BASE_URL)

    detail_response = client.get(
        f"{BASE_URL}/{booking_id}"
    )

    assert list_response.status_code == 200

    assert detail_response.status_code == 200

    for data in (
        list_response.json()[0],
        detail_response.json(),
    ):

        assert "password_hash" not in data

        assert "token" not in data

        assert "permissions" not in data


@pytest.mark.security
def test_customer_cannot_gain_admin_fields(api):

    client, provider, _ = api

    booking = create_booking(
        client,
        provider,
    )

    provider.identity = make_identity(1)

    booking_id = booking["booking_id"]

    response = client.get(
        f"{CUSTOMER_URL}/{booking_id}"
    )

    assert response.status_code == 200

    data = response.json()

    assert "user_id" not in data

    assert "username" not in data

    for rental in data["rentals"]:

        assert "unit_id" not in rental

        assert "asset_tag" not in rental

        assert "unit_status" not in rental


# 唯讀查詢測試

def test_admin_queries_are_read_only(
    api,
    monkeypatch,
):

    client, provider, engine = api

    booking = create_booking(
        client,
        provider,
    )

    booking_id = booking["booking_id"]

    monkeypatch.setattr(
        availability_service,
        "utc_now",
        lambda: NOW + timedelta(minutes=16),
    )

    list_response = client.get(BASE_URL)

    detail_response = client.get(
        f"{BASE_URL}/{booking_id}"
    )

    assert list_response.status_code == 200

    assert detail_response.status_code == 200

    with Session(engine) as db:

        stored_booking = db.get(
            Booking,
            booking_id,
        )

        rental = db.scalar(
            select(Rental).where(
                Rental.booking_id == booking_id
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

# 管理員借出器材 API 測試

CHECKOUT_TIME = datetime(
    2030, 1, 10, 2, 0
)


def make_checkout_admin():

    return make_identity(
        number=300,
        role=UserRole.ADMIN,
        permissions=["checkout_rentals"],
    )


def prepare_checkout_booking(
    client,
    provider,
    engine,
    monkeypatch,
    quantity=1,
):

    booking = create_booking(
        client,
        provider,
        quantity=quantity,
    )

    booking_id = booking["booking_id"]

    # 準備已付款的測試訂單

    with Session(engine) as db:

        record = db.get(
            Booking,
            booking_id,
        )

        record.status = "confirmed"

        rentals = db.scalars(
            select(Rental).where(
                Rental.booking_id == booking_id
            )
        ).all()

        for rental in rentals:

            rental.status = "confirmed"

        db.add(
            Payment(
                booking_id=booking_id,
                provider="ecpay",
                merchant_trade_no=(
                    f"TEST-CHECKOUT-{booking_id}"
                ),
                provider_trade_no=(
                    f"TEST-TRADE-{booking_id}"
                ),
                amount=record.total_amount,
                status="paid",
                payment_type="credit",
                paid_at=NOW,
                created_at=NOW,
            )
        )

        db.commit()

    # 將測試時間移至租借開始時間

    monkeypatch.setattr(
        availability_service,
        "utc_now",
        lambda: CHECKOUT_TIME,
    )

    return booking_id


def checkout_url(booking_id):

    return (
        f"{BASE_URL}/{booking_id}/checkout"
    )


def get_checkout_event_count(
    engine,
    booking_id,
):

    with Session(engine) as db:

        return db.scalar(
            select(
                func.count(RentalEvent.event_id)
            )
            .join(
                Rental,
                RentalEvent.rental_id
                == Rental.rental_id,
            )
            .where(
                Rental.booking_id == booking_id,
                RentalEvent.event_type
                == "checked_out",
            )
        )


# 1. 管理員成功借出器材

@pytest.mark.contract
def test_checkout_api_success(
    api,
    monkeypatch,
):

    client, provider, engine = api

    booking_id = prepare_checkout_booking(
        client,
        provider,
        engine,
        monkeypatch,
    )

    provider.identity = make_checkout_admin()

    response = client.post(
        checkout_url(booking_id)
    )

    assert response.status_code == 200

    data = response.json()

    assert data["booking_id"] == booking_id

    assert data["status"] == "confirmed"

    assert len(data["rentals"]) == 1

    assert (
        data["rentals"][0]["status"]
        == "checked_out"
    )

    assert set(data) == {
        "booking_id",
        "booking_number",
        "total_amount",
        "status",
        "payment_deadline_at",
        "created_at",
        "rentals",
    }

    with Session(engine) as db:

        rental = db.scalar(
            select(Rental).where(
                Rental.booking_id == booking_id
            )
        )

        assert rental.status == "checked_out"

        unit = db.get(
            EquipmentUnit,
            rental.unit_id,
        )

        assert unit.unit_status == "available"

        payment = db.scalar(
            select(Payment).where(
                Payment.booking_id == booking_id
            )
        )

        assert payment.status == "paid"

    assert get_checkout_event_count(
        engine,
        booking_id,
    ) == 1


# 2. Owner 可以直接借出

@pytest.mark.security
def test_checkout_api_owner(
    api,
    monkeypatch,
):

    client, provider, engine = api

    booking_id = prepare_checkout_booking(
        client,
        provider,
        engine,
        monkeypatch,
    )

    provider.identity = make_owner()

    response = client.post(
        checkout_url(booking_id)
    )

    assert response.status_code == 200


# 3. 一次借出多台器材

def test_checkout_api_multiple_units(
    api,
    monkeypatch,
):

    client, provider, engine = api

    booking_id = prepare_checkout_booking(
        client,
        provider,
        engine,
        monkeypatch,
        quantity=3,
    )

    provider.identity = make_checkout_admin()

    response = client.post(
        checkout_url(booking_id)
    )

    assert response.status_code == 200

    rentals = response.json()["rentals"]

    assert len(rentals) == 3

    assert all(
        rental["status"] == "checked_out"
        for rental in rentals
    )

    assert get_checkout_event_count(
        engine,
        booking_id,
    ) == 3


# 4. 重複借出不得新增重複事件

def test_checkout_api_repeated_request(
    api,
    monkeypatch,
):

    client, provider, engine = api

    booking_id = prepare_checkout_booking(
        client,
        provider,
        engine,
        monkeypatch,
        quantity=2,
    )

    provider.identity = make_checkout_admin()

    first = client.post(
        checkout_url(booking_id)
    )

    second = client.post(
        checkout_url(booking_id)
    )

    assert first.status_code == 200

    assert second.status_code == 200

    assert first.json() == second.json()

    assert get_checkout_event_count(
        engine,
        booking_id,
    ) == 2


# 5. 未登入不得借出

@pytest.mark.security
def test_checkout_api_requires_login(api):

    client, provider, _ = api

    provider.identity = None

    response = client.post(
        checkout_url(1)
    )

    assert_error(
        response,
        401,
        "authentication_required",
    )


# 6. Customer 不得借出

@pytest.mark.security
def test_checkout_api_customer_denied(
    api,
    monkeypatch,
):

    client, provider, engine = api

    booking_id = prepare_checkout_booking(
        client,
        provider,
        engine,
        monkeypatch,
    )

    provider.identity = make_identity(
        permissions=["checkout_rentals"],
    )

    response = client.post(
        checkout_url(booking_id)
    )

    assert_error(
        response,
        403,
        "permission_denied",
    )

    assert get_checkout_event_count(
        engine,
        booking_id,
    ) == 0


# 7. 只有查詢權限不得借出

@pytest.mark.security
def test_checkout_api_view_only_admin(
    api,
    monkeypatch,
):

    client, provider, engine = api

    booking_id = prepare_checkout_booking(
        client,
        provider,
        engine,
        monkeypatch,
    )

    provider.identity = make_admin()

    response = client.post(
        checkout_url(booking_id)
    )

    assert_error(
        response,
        403,
        "permission_denied",
    )

    assert get_checkout_event_count(
        engine,
        booking_id,
    ) == 0


# 8. 其他管理員權限不得代替借出權限

@pytest.mark.security
@pytest.mark.parametrize(
    "permission",
    [
        "view_rentals",
        "edit_rentals",
        "return_rentals",
        "cancel_rentals",
        "update_equipment",
    ],
)
def test_checkout_api_wrong_permission(
    api,
    permission,
):

    client, provider, _ = api

    provider.identity = make_identity(
        number=300,
        role=UserRole.ADMIN,
        permissions=[permission],
    )

    response = client.post(
        checkout_url(1)
    )

    assert_error(
        response,
        403,
        "permission_denied",
    )


# 9. 停用帳號不得借出

@pytest.mark.security
@pytest.mark.parametrize(
    "role",
    [
        UserRole.ADMIN,
        UserRole.OWNER,
    ],
)
def test_checkout_api_inactive_account(
    api,
    role,
):

    client, provider, _ = api

    provider.identity = make_identity(
        number=300,
        role=role,
        permissions=["checkout_rentals"],
        is_active=False,
    )

    response = client.post(
        checkout_url(1)
    )

    assert_error(
        response,
        403,
        "account_inactive",
    )


# 10. 身分驗證服務不可用

@pytest.mark.security
def test_checkout_api_auth_unavailable(api):

    client, _, _ = api

    app.dependency_overrides[
        get_auth_provider
    ] = lambda: UnavailableAuthProvider()

    response = client.post(
        checkout_url(1)
    )

    assert_error(
        response,
        503,
        "authentication_unavailable",
    )


# 11. 不合法訂單 ID

@pytest.mark.contract
@pytest.mark.parametrize(
    "booking_id",
    [
        0,
        -1,
        2**63,
        "invalid",
        "1.5",
    ],
)
def test_checkout_api_invalid_booking_id(
    api,
    booking_id,
):

    client, provider, _ = api

    provider.identity = make_checkout_admin()

    response = client.post(
        checkout_url(booking_id)
    )

    assert_error(
        response,
        422,
        "validation_error",
    )


# 12. 找不到訂單

@pytest.mark.contract
def test_checkout_api_booking_not_found(api):

    client, provider, _ = api

    provider.identity = make_checkout_admin()

    response = client.post(
        checkout_url(999)
    )

    assert_error(
        response,
        404,
        "booking_not_found",
    )


# 13. 未確認訂單不得借出

def test_checkout_api_pending_booking(api):

    client, provider, engine = api

    booking = create_booking(
        client,
        provider,
    )

    booking_id = booking["booking_id"]

    provider.identity = make_checkout_admin()

    response = client.post(
        checkout_url(booking_id)
    )

    assert_error(
        response,
        409,
        "booking_not_checkoutable",
    )

    assert get_checkout_event_count(
        engine,
        booking_id,
    ) == 0


# 14. 未付款不得借出

def test_checkout_api_unpaid_booking(api):

    client, provider, engine = api

    booking = create_booking(
        client,
        provider,
    )

    booking_id = booking["booking_id"]

    set_status(
        engine,
        booking_id,
        "confirmed",
        "confirmed",
    )

    provider.identity = make_checkout_admin()

    response = client.post(
        checkout_url(booking_id)
    )

    assert_error(
        response,
        409,
        "booking_payment_not_verified",
    )


# 15. 尚未到租借時間不得借出

def test_checkout_api_before_start(
    api,
    monkeypatch,
):

    client, provider, engine = api

    booking_id = prepare_checkout_booking(
        client,
        provider,
        engine,
        monkeypatch,
    )

    monkeypatch.setattr(
        availability_service,
        "utc_now",
        lambda: CHECKOUT_TIME - timedelta(seconds=1),
    )

    provider.identity = make_checkout_admin()

    response = client.post(
        checkout_url(booking_id)
    )

    assert_error(
        response,
        409,
        "rental_not_started",
    )


# 16. 已超過租借時間不得借出

def test_checkout_api_after_end(
    api,
    monkeypatch,
):

    client, provider, engine = api

    booking_id = prepare_checkout_booking(
        client,
        provider,
        engine,
        monkeypatch,
    )

    monkeypatch.setattr(
        availability_service,
        "utc_now",
        lambda: CHECKOUT_TIME + timedelta(days=2),
    )

    provider.identity = make_checkout_admin()

    response = client.post(
        checkout_url(booking_id)
    )

    assert_error(
        response,
        409,
        "rental_period_ended",
    )


# 17. 維護中或退役器材不得借出

@pytest.mark.parametrize(
    "unit_status",
    [
        "maintenance",
        "retired",
    ],
)
def test_checkout_api_unavailable_unit(
    api,
    monkeypatch,
    unit_status,
):

    client, provider, engine = api

    booking_id = prepare_checkout_booking(
        client,
        provider,
        engine,
        monkeypatch,
    )

    with Session(engine) as db:

        rental = db.scalar(
            select(Rental).where(
                Rental.booking_id == booking_id
            )
        )

        unit = db.get(
            EquipmentUnit,
            rental.unit_id,
        )

        unit.unit_status = unit_status

        if unit_status == "maintenance":

            unit.maintenance_cycle = 1

            unit.maintenance_started_at = NOW

        db.commit()

    provider.identity = make_checkout_admin()

    response = client.post(
        checkout_url(booking_id)
    )

    assert_error(
        response,
        409,
        "reserved_unit_unavailable",
    )

    assert get_checkout_event_count(
        engine,
        booking_id,
    ) == 0


# 18. 部分器材不可用時必須整筆拒絕

def test_checkout_api_atomic_failure(
    api,
    monkeypatch,
):

    client, provider, engine = api

    booking_id = prepare_checkout_booking(
        client,
        provider,
        engine,
        monkeypatch,
        quantity=3,
    )

    with Session(engine) as db:

        rentals = db.scalars(
            select(Rental)
            .where(
                Rental.booking_id == booking_id
            )
            .order_by(Rental.rental_id)
        ).all()

        unit = db.get(
            EquipmentUnit,
            rentals[-1].unit_id,
        )

        unit.unit_status = "maintenance"

        unit.maintenance_cycle = 1

        unit.maintenance_started_at = NOW

        db.commit()

    provider.identity = make_checkout_admin()

    response = client.post(
        checkout_url(booking_id)
    )

    assert_error(
        response,
        409,
        "reserved_unit_unavailable",
    )

    with Session(engine) as db:

        rentals = db.scalars(
            select(Rental).where(
                Rental.booking_id == booking_id
            )
        ).all()

        assert len(rentals) == 3

        assert all(
            rental.status == "confirmed"
            for rental in rentals
        )

    assert get_checkout_event_count(
        engine,
        booking_id,
    ) == 0


# 19. Swagger 必須包含借出 API

@pytest.mark.contract
def test_checkout_api_openapi(api):

    client, _, _ = api

    response = client.get("/openapi.json")

    assert response.status_code == 200

    paths = response.json()["paths"]

    path = (
        "/api/v1/admin/bookings/"
        "{booking_id}/checkout"
    )

    assert path in paths

    operation = paths[path]["post"]

    assert "requestBody" not in operation

    assert {
        "200",
        "401",
        "403",
        "404",
        "409",
        "422",
        "503",
    }.issubset(
        operation["responses"]
    )

    schema = (
        operation["responses"]["200"]
        ["content"]["application/json"]
        ["schema"]
    )

    assert schema["$ref"] == (
        "#/components/schemas/BookingRead"
    )

# 管理員歸還器材 API 測試

RETURN_TIME = CHECKOUT_TIME + timedelta(hours=1)


def make_return_admin():

    return make_identity(
        number=301,
        role=UserRole.ADMIN,
        permissions=["return_rentals"],
    )


def return_url(booking_id):

    return f"{BASE_URL}/{booking_id}/return"


def prepare_return_booking(
    client,
    provider,
    engine,
    monkeypatch,
    quantity=1,
):

    booking_id = prepare_checkout_booking(
        client,
        provider,
        engine,
        monkeypatch,
        quantity=quantity,
    )

    provider.identity = make_checkout_admin()

    response = client.post(
        checkout_url(booking_id)
    )

    assert response.status_code == 200

    monkeypatch.setattr(
        availability_service,
        "utc_now",
        lambda: RETURN_TIME,
    )

    return booking_id


def get_return_event_count(
    engine,
    booking_id,
):

    with Session(engine) as db:

        return db.scalar(
            select(
                func.count(RentalEvent.event_id)
            )
            .join(
                Rental,
                RentalEvent.rental_id
                == Rental.rental_id,
            )
            .where(
                Rental.booking_id == booking_id,
                RentalEvent.event_type == "returned",
            )
        )


def assert_returned_booking(
    engine,
    booking_id,
    quantity,
):

    with Session(engine) as db:

        booking = db.get(
            Booking,
            booking_id,
        )

        assert booking.status == "completed"

        rentals = db.scalars(
            select(Rental).where(
                Rental.booking_id == booking_id
            )
        ).all()

        assert len(rentals) == quantity

        for rental in rentals:

            assert rental.status == "returned"

            unit = db.get(
                EquipmentUnit,
                rental.unit_id,
            )

            assert unit.unit_status == "maintenance"

            assert unit.maintenance_cycle == 1

            assert (
                unit.maintenance_started_at
                == RETURN_TIME
            )

        payment = db.scalar(
            select(Payment).where(
                Payment.booking_id == booking_id
            )
        )

        assert payment.status == "paid"

    assert get_return_event_count(
        engine,
        booking_id,
    ) == quantity


# 1. 管理員成功歸還器材

@pytest.mark.contract
def test_return_api_success(
    api,
    monkeypatch,
):

    client, provider, engine = api

    booking_id = prepare_return_booking(
        client,
        provider,
        engine,
        monkeypatch,
    )

    provider.identity = make_return_admin()

    response = client.post(
        return_url(booking_id)
    )

    assert response.status_code == 200

    data = response.json()

    assert data["booking_id"] == booking_id

    assert data["status"] == "completed"

    assert len(data["rentals"]) == 1

    assert (
        data["rentals"][0]["status"]
        == "returned"
    )

    assert set(data) == {
        "booking_id",
        "booking_number",
        "total_amount",
        "status",
        "payment_deadline_at",
        "created_at",
        "rentals",
    }

    assert_returned_booking(
        engine,
        booking_id,
        quantity=1,
    )


# 2. Owner 可以直接歸還器材

@pytest.mark.security
def test_return_api_owner(
    api,
    monkeypatch,
):

    client, provider, engine = api

    booking_id = prepare_return_booking(
        client,
        provider,
        engine,
        monkeypatch,
    )

    provider.identity = make_owner()

    response = client.post(
        return_url(booking_id)
    )

    assert response.status_code == 200

    assert_returned_booking(
        engine,
        booking_id,
        quantity=1,
    )


# 3. 整筆訂單歸還多台器材

def test_return_api_multiple_units(
    api,
    monkeypatch,
):

    client, provider, engine = api

    booking_id = prepare_return_booking(
        client,
        provider,
        engine,
        monkeypatch,
        quantity=3,
    )

    provider.identity = make_return_admin()

    response = client.post(
        return_url(booking_id)
    )

    assert response.status_code == 200

    rentals = response.json()["rentals"]

    assert len(rentals) == 3

    assert all(
        rental["status"] == "returned"
        for rental in rentals
    )

    assert_returned_booking(
        engine,
        booking_id,
        quantity=3,
    )


# 4. 重複歸還不得重複建立維護週期

def test_return_api_repeated_request(
    api,
    monkeypatch,
):

    client, provider, engine = api

    booking_id = prepare_return_booking(
        client,
        provider,
        engine,
        monkeypatch,
        quantity=2,
    )

    provider.identity = make_return_admin()

    first = client.post(
        return_url(booking_id)
    )

    assert first.status_code == 200

    monkeypatch.setattr(
        availability_service,
        "utc_now",
        lambda: RETURN_TIME + timedelta(hours=1),
    )

    second = client.post(
        return_url(booking_id)
    )

    assert second.status_code == 200

    assert first.json() == second.json()

    assert_returned_booking(
        engine,
        booking_id,
        quantity=2,
    )


# 5. 未登入不得歸還

@pytest.mark.security
def test_return_api_requires_login(api):

    client, provider, _ = api

    provider.identity = None

    response = client.post(
        return_url(1)
    )

    assert_error(
        response,
        401,
        "authentication_required",
    )


# 6. Customer 不得執行管理員歸還

@pytest.mark.security
def test_return_api_customer_denied(
    api,
    monkeypatch,
):

    client, provider, engine = api

    booking_id = prepare_return_booking(
        client,
        provider,
        engine,
        monkeypatch,
    )

    provider.identity = make_identity(
        permissions=["return_rentals"],
    )

    response = client.post(
        return_url(booking_id)
    )

    assert_error(
        response,
        403,
        "permission_denied",
    )

    assert get_return_event_count(
        engine,
        booking_id,
    ) == 0

    with Session(engine) as db:

        booking = db.get(
            Booking,
            booking_id,
        )

        assert booking.status == "confirmed"

        rentals = db.scalars(
            select(Rental).where(
                Rental.booking_id == booking_id
            )
        ).all()

        assert all(
            rental.status == "checked_out"
            for rental in rentals
        )


# 7. 其他管理員權限不能取代歸還權限

@pytest.mark.security
@pytest.mark.parametrize(
    "permission",
    [
        "view_rentals",
        "edit_rentals",
        "checkout_rentals",
        "cancel_rentals",
        "update_equipment",
        "manage_equipment",
    ],
)
def test_return_api_wrong_permission(
    api,
    permission,
):

    client, provider, _ = api

    provider.identity = make_identity(
        number=301,
        role=UserRole.ADMIN,
        permissions=[permission],
    )

    response = client.post(
        return_url(1)
    )

    assert_error(
        response,
        403,
        "permission_denied",
    )


# 8. 停用帳號不得歸還

@pytest.mark.security
@pytest.mark.parametrize(
    "role",
    [
        UserRole.ADMIN,
        UserRole.OWNER,
    ],
)
def test_return_api_inactive_account(
    api,
    role,
):

    client, provider, _ = api

    provider.identity = make_identity(
        number=301,
        role=role,
        permissions=["return_rentals"],
        is_active=False,
    )

    response = client.post(
        return_url(1)
    )

    assert_error(
        response,
        403,
        "account_inactive",
    )


# 9. 身分驗證服務不可用

@pytest.mark.security
def test_return_api_auth_unavailable(api):

    client, _, _ = api

    app.dependency_overrides[
        get_auth_provider
    ] = lambda: UnavailableAuthProvider()

    response = client.post(
        return_url(1)
    )

    assert_error(
        response,
        503,
        "authentication_unavailable",
    )


# 10. 不合法訂單 ID

@pytest.mark.contract
@pytest.mark.parametrize(
    "booking_id",
    [
        0,
        -1,
        2**63,
        "invalid",
        "1.5",
    ],
)
def test_return_api_invalid_booking_id(
    api,
    booking_id,
):

    client, provider, _ = api

    provider.identity = make_return_admin()

    response = client.post(
        return_url(booking_id)
    )

    assert_error(
        response,
        422,
        "validation_error",
    )


# 11. 找不到訂單

@pytest.mark.contract
def test_return_api_booking_not_found(api):

    client, provider, _ = api

    provider.identity = make_return_admin()

    response = client.post(
        return_url(999)
    )

    assert_error(
        response,
        404,
        "booking_not_found",
    )


# 12. 未付款訂單不得歸還

def test_return_api_pending_booking(api):

    client, provider, engine = api

    booking = create_booking(
        client,
        provider,
    )

    booking_id = booking["booking_id"]

    provider.identity = make_return_admin()

    response = client.post(
        return_url(booking_id)
    )

    assert response.status_code == 409

    assert get_return_event_count(
        engine,
        booking_id,
    ) == 0

    with Session(engine) as db:

        record = db.get(
            Booking,
            booking_id,
        )

        assert record.status == "pending_payment"


# 13. 已付款但尚未借出不得歸還

def test_return_api_not_checked_out(
    api,
    monkeypatch,
):

    client, provider, engine = api

    booking_id = prepare_checkout_booking(
        client,
        provider,
        engine,
        monkeypatch,
    )

    provider.identity = make_return_admin()

    response = client.post(
        return_url(booking_id)
    )

    assert response.status_code == 409

    assert get_return_event_count(
        engine,
        booking_id,
    ) == 0

    with Session(engine) as db:

        rental = db.scalar(
            select(Rental).where(
                Rental.booking_id == booking_id
            )
        )

        assert rental.status == "confirmed"

        unit = db.get(
            EquipmentUnit,
            rental.unit_id,
        )

        assert unit.unit_status == "available"

        assert unit.maintenance_cycle == 0


# 14. 提前歸還器材

def test_return_api_early_return(
    api,
    monkeypatch,
):

    client, provider, engine = api

    booking_id = prepare_return_booking(
        client,
        provider,
        engine,
        monkeypatch,
    )

    with Session(engine) as db:

        rental = db.scalar(
            select(Rental).where(
                Rental.booking_id == booking_id
            )
        )

        assert RETURN_TIME < rental.end_at

    provider.identity = make_return_admin()

    response = client.post(
        return_url(booking_id)
    )

    assert response.status_code == 200

    assert_returned_booking(
        engine,
        booking_id,
        quantity=1,
    )


# 15. 逾期仍然可以歸還器材

def test_return_api_overdue_return(
    api,
    monkeypatch,
):

    client, provider, engine = api

    booking_id = prepare_return_booking(
        client,
        provider,
        engine,
        monkeypatch,
    )

    with Session(engine) as db:

        rental = db.scalar(
            select(Rental).where(
                Rental.booking_id == booking_id
            )
        )

        overdue_time = (
            rental.end_at + timedelta(hours=2)
        )

    monkeypatch.setattr(
        availability_service,
        "utc_now",
        lambda: overdue_time,
    )

    provider.identity = make_return_admin()

    response = client.post(
        return_url(booking_id)
    )

    assert response.status_code == 200

    assert response.json()["status"] == "completed"

    with Session(engine) as db:

        rental = db.scalar(
            select(Rental).where(
                Rental.booking_id == booking_id
            )
        )

        assert rental.status == "returned"

        unit = db.get(
            EquipmentUnit,
            rental.unit_id,
        )

        assert unit.unit_status == "maintenance"

        assert unit.maintenance_cycle == 1

        assert (
            unit.maintenance_started_at
            == overdue_time
        )

        event = db.scalar(
            select(RentalEvent).where(
                RentalEvent.rental_id
                == rental.rental_id,
                RentalEvent.event_type
                == "returned",
            )
        )

        assert "逾期歸還" in event.notes

        # The overdue alert stays as history, already closed by the return.
        from app.models import Alert

        alert = db.scalar(select(Alert).where(Alert.alert_type == "overdue"))

        assert (alert.rental_id, alert.status) == (rental.rental_id, "resolved")


# 16. 退役器材歸還後不得恢復出租

def test_return_api_retired_unit(
    api,
    monkeypatch,
):

    client, provider, engine = api

    booking_id = prepare_return_booking(
        client,
        provider,
        engine,
        monkeypatch,
    )

    with Session(engine) as db:

        rental = db.scalar(
            select(Rental).where(
                Rental.booking_id == booking_id
            )
        )

        unit = db.get(
            EquipmentUnit,
            rental.unit_id,
        )

        # 模擬歷史或外部異常狀態

        unit.unit_status = "retired"

        original_cycle = unit.maintenance_cycle

        db.commit()

    provider.identity = make_return_admin()

    response = client.post(
        return_url(booking_id)
    )

    assert response.status_code == 200

    assert response.json()["status"] == "completed"

    with Session(engine) as db:

        rental = db.scalar(
            select(Rental).where(
                Rental.booking_id == booking_id
            )
        )

        assert rental.status == "returned"

        unit = db.get(
            EquipmentUnit,
            rental.unit_id,
        )

        assert unit.unit_status == "retired"

        assert (
            unit.maintenance_cycle
            == original_cycle
        )

    assert get_return_event_count(
        engine,
        booking_id,
    ) == 1


# 17. 部分租借狀態異常時必須整筆拒絕

def test_return_api_atomic_failure(
    api,
    monkeypatch,
):

    client, provider, engine = api

    booking_id = prepare_return_booking(
        client,
        provider,
        engine,
        monkeypatch,
        quantity=3,
    )

    with Session(engine) as db:

        rentals = db.scalars(
            select(Rental)
            .where(
                Rental.booking_id == booking_id
            )
            .order_by(Rental.rental_id)
        ).all()

        rentals[-1].status = "confirmed"

        db.commit()

    provider.identity = make_return_admin()

    response = client.post(
        return_url(booking_id)
    )

    assert response.status_code == 409

    with Session(engine) as db:

        booking = db.get(
            Booking,
            booking_id,
        )

        assert booking.status == "confirmed"

        rentals = db.scalars(
            select(Rental)
            .where(
                Rental.booking_id == booking_id
            )
            .order_by(Rental.rental_id)
        ).all()

        assert [
            rental.status
            for rental in rentals
        ] == [
            "checked_out",
            "checked_out",
            "confirmed",
        ]

        for rental in rentals:

            unit = db.get(
                EquipmentUnit,
                rental.unit_id,
            )

            assert unit.unit_status == "available"

            assert unit.maintenance_cycle == 0

    assert get_return_event_count(
        engine,
        booking_id,
    ) == 0


# 18. Swagger 必須包含歸還 API

@pytest.mark.contract
def test_return_api_openapi(api):

    client, _, _ = api

    response = client.get("/openapi.json")

    assert response.status_code == 200

    paths = response.json()["paths"]

    path = (
        "/api/v1/admin/bookings/"
        "{booking_id}/return"
    )

    assert path in paths

    operation = paths[path]["post"]

    assert "requestBody" not in operation

    assert {
        "200",
        "401",
        "403",
        "404",
        "409",
        "422",
        "503",
    }.issubset(
        operation["responses"]
    )

    schema = (
        operation["responses"]["200"]
        ["content"]["application/json"]
        ["schema"]
    )

    assert schema["$ref"] == (
        "#/components/schemas/BookingRead"
    )

# 租借事件紀錄 API 測試

def booking_events_url(booking_id):

    return f"{BASE_URL}/{booking_id}/events"


def prepare_booking_events(
    client,
    provider,
    engine,
    quantity=1,
):

    booking = create_booking(
        client,
        provider,
        quantity=quantity,
    )

    booking_id = booking["booking_id"]

    with Session(engine) as db:

        rentals = db.scalars(
            select(Rental)
            .where(
                Rental.booking_id == booking_id
            )
            .order_by(Rental.rental_id)
        ).all()

        for index, event_type in enumerate(
            [
                "confirmed",
                "checked_out",
                "returned",
            ]
        ):

            for rental in rentals:

                event = RentalEvent(
                    rental_id=rental.rental_id,
                    event_type=event_type,
                    occurred_at=(
                        NOW + timedelta(hours=index)
                    ),
                    notes=f"測試事件：{event_type}",
                )

                db.add(event)

        db.commit()

    provider.identity = make_admin()

    return booking_id


def count_booking_events(engine, booking_id):

    with Session(engine) as db:

        return db.scalar(
            select(
                func.count(RentalEvent.event_id)
            )
            .join(
                Rental,
                RentalEvent.rental_id
                == Rental.rental_id,
            )
            .where(
                Rental.booking_id == booking_id
            )
        )


# 1. 管理員成功查詢事件

@pytest.mark.contract
def test_booking_events_api_success(api):

    client, provider, engine = api

    booking_id = prepare_booking_events(
        client,
        provider,
        engine,
    )

    response = client.get(
        booking_events_url(booking_id)
    )

    assert response.status_code == 200

    data = response.json()

    assert len(data) == 3

    assert [
        event["event_type"]
        for event in data
    ] == [
        "confirmed",
        "checked_out",
        "returned",
    ]

    for event in data:

        assert set(event) == {
            "event_id",
            "rental_id",
            "booking_id",
            "unit_id",
            "asset_tag",
            "event_type",
            "occurred_at",
            "notes",
        }

        assert event["booking_id"] == booking_id

        assert event["asset_tag"]

        assert event["occurred_at"].endswith(
            ("Z", "+00:00")
        )


# 2. Owner 可以查詢

@pytest.mark.security
def test_booking_events_api_owner(api):

    client, provider, engine = api

    booking_id = prepare_booking_events(
        client,
        provider,
        engine,
    )

    provider.identity = make_owner()

    response = client.get(
        booking_events_url(booking_id)
    )

    assert response.status_code == 200

    assert len(response.json()) == 3


# 3. 沒有事件時回傳空陣列

@pytest.mark.contract
def test_booking_events_api_empty(api):

    client, provider, engine = api

    booking = create_booking(
        client,
        provider,
    )

    provider.identity = make_admin()

    response = client.get(
        booking_events_url(
            booking["booking_id"]
        )
    )

    assert response.status_code == 200

    assert response.json() == []


# 4. 多台器材事件

def test_booking_events_api_multiple_units(api):

    client, provider, engine = api

    booking_id = prepare_booking_events(
        client,
        provider,
        engine,
        quantity=3,
    )

    response = client.get(
        booking_events_url(booking_id)
    )

    assert response.status_code == 200

    data = response.json()

    assert len(data) == 9

    assert len({
        event["unit_id"]
        for event in data
    }) == 3

    assert len({
        event["rental_id"]
        for event in data
    }) == 3

    assert [
        event["event_type"]
        for event in data
    ] == (
        ["confirmed"] * 3
        + ["checked_out"] * 3
        + ["returned"] * 3
    )


# 5. 相同時間按照 event_id 排序

def test_booking_events_api_stable_order(api):

    client, provider, engine = api

    booking_id = prepare_booking_events(
        client,
        provider,
        engine,
        quantity=3,
    )

    response = client.get(
        booking_events_url(booking_id)
    )

    assert response.status_code == 200

    data = response.json()

    for event_type in [
        "confirmed",
        "checked_out",
        "returned",
    ]:

        ids = [
            event["event_id"]
            for event in data
            if event["event_type"] == event_type
        ]

        assert ids == sorted(ids)


# 6. 不得混入其他訂單事件

def test_booking_events_api_booking_isolation(api):

    client, provider, engine = api

    first_id = prepare_booking_events(
        client,
        provider,
        engine,
    )

    second_id = prepare_booking_events(
        client,
        provider,
        engine,
    )

    assert first_id != second_id

    for booking_id in [first_id, second_id]:

        response = client.get(
            booking_events_url(booking_id)
        )

        assert response.status_code == 200

        data = response.json()

        assert len(data) == 3

        assert all(
            event["booking_id"] == booking_id
            for event in data
        )


# 7. 分頁查詢

@pytest.mark.contract
@pytest.mark.parametrize(
    "limit,offset",
    [
        (1, 0),
        (2, 0),
        (2, 1),
        (3, 0),
        (100, 0),
        (1, 3),
        (1, 100),
    ],
)
def test_booking_events_api_pagination(
    api,
    limit,
    offset,
):

    client, provider, engine = api

    booking_id = prepare_booking_events(
        client,
        provider,
        engine,
    )

    all_events = client.get(
        booking_events_url(booking_id)
    )

    assert all_events.status_code == 200

    response = client.get(
        booking_events_url(booking_id),
        params={
            "limit": limit,
            "offset": offset,
        },
    )

    assert response.status_code == 200

    assert response.json() == (
        all_events.json()[offset:offset + limit]
    )


# 8. 查詢不得新增或修改事件

def test_booking_events_api_read_only(api):

    client, provider, engine = api

    booking_id = prepare_booking_events(
        client,
        provider,
        engine,
    )

    before = count_booking_events(
        engine,
        booking_id,
    )

    first = client.get(
        booking_events_url(booking_id)
    )

    second = client.get(
        booking_events_url(booking_id)
    )

    assert first.status_code == 200

    assert second.status_code == 200

    assert first.json() == second.json()

    assert count_booking_events(
        engine,
        booking_id,
    ) == before


# 9. 未登入不得查詢

@pytest.mark.security
def test_booking_events_api_requires_login(api):

    client, provider, engine = api

    booking_id = prepare_booking_events(
        client,
        provider,
        engine,
    )

    provider.identity = None

    response = client.get(
        booking_events_url(booking_id)
    )

    assert_error(
        response,
        401,
        "authentication_required",
    )


# 10. Customer 不得查詢

@pytest.mark.security
def test_booking_events_api_customer_denied(api):

    client, provider, engine = api

    booking_id = prepare_booking_events(
        client,
        provider,
        engine,
    )

    provider.identity = make_identity(
        number=400,
        role=UserRole.CUSTOMER,
        permissions=["view_rentals"],
    )

    response = client.get(
        booking_events_url(booking_id)
    )

    assert_error(
        response,
        403,
        "permission_denied",
    )


# 11. 其他權限不能取代查詢權限

@pytest.mark.security
@pytest.mark.parametrize(
    "permission",
    [
        "checkout_rentals",
        "return_rentals",
        "edit_rentals",
        "cancel_rentals",
        "update_equipment",
        "view_products_inventory",
    ],
)
def test_booking_events_api_wrong_permission(
    api,
    permission,
):

    client, provider, engine = api

    booking_id = prepare_booking_events(
        client,
        provider,
        engine,
    )

    provider.identity = make_identity(
        number=401,
        role=UserRole.ADMIN,
        permissions=[permission],
    )

    response = client.get(
        booking_events_url(booking_id)
    )

    assert_error(
        response,
        403,
        "permission_denied",
    )


# 12. 停用帳號不得查詢

@pytest.mark.security
@pytest.mark.parametrize(
    "role",
    [
        UserRole.ADMIN,
        UserRole.OWNER,
    ],
)
def test_booking_events_api_inactive_account(
    api,
    role,
):

    client, provider, engine = api

    booking_id = prepare_booking_events(
        client,
        provider,
        engine,
    )

    provider.identity = make_identity(
        number=402,
        role=role,
        permissions=["view_rentals"],
        is_active=False,
    )

    response = client.get(
        booking_events_url(booking_id)
    )

    assert_error(
        response,
        403,
        "account_inactive",
    )


# 13. 身分驗證服務不可用

@pytest.mark.security
def test_booking_events_api_auth_unavailable(api):

    client, provider, engine = api

    booking_id = prepare_booking_events(
        client,
        provider,
        engine,
    )

    app.dependency_overrides[
        get_auth_provider
    ] = lambda: UnavailableAuthProvider()

    response = client.get(
        booking_events_url(booking_id)
    )

    assert_error(
        response,
        503,
        "authentication_unavailable",
    )


# 14. 偽造 Header 不得查詢

@pytest.mark.security
def test_booking_events_api_fake_headers(api):

    client, provider, engine = api

    booking_id = prepare_booking_events(
        client,
        provider,
        engine,
    )

    provider.identity = None

    response = client.get(
        booking_events_url(booking_id),
        headers={
            "X-User-Id": "fake-owner",
            "X-Role": "Owner",
        },
    )

    assert_error(
        response,
        401,
        "authentication_required",
    )


# 15. 不合法訂單 ID

@pytest.mark.contract
@pytest.mark.parametrize(
    "booking_id",
    [
        0,
        -1,
        2**63,
        "invalid",
        "1.5",
    ],
)
def test_booking_events_api_invalid_booking_id(
    api,
    booking_id,
):

    client, provider, engine = api

    provider.identity = make_admin()

    response = client.get(
        booking_events_url(booking_id)
    )

    assert_error(
        response,
        422,
        "validation_error",
    )


# 16. 找不到指定訂單

@pytest.mark.contract
def test_booking_events_api_not_found(api):

    client, provider, engine = api

    provider.identity = make_admin()

    response = client.get(
        booking_events_url(999)
    )

    assert_error(
        response,
        404,
        "booking_not_found",
    )


# 17. 不合法分頁參數

@pytest.mark.contract
@pytest.mark.parametrize(
    "params",
    [
        {"limit": 0},
        {"limit": -1},
        {"limit": 101},
        {"limit": "invalid"},
        {"limit": "1.5"},
        {"offset": -1},
        {"offset": 2**63},
        {"offset": "invalid"},
        {"offset": "1.5"},
    ],
)
def test_booking_events_api_invalid_pagination(
    api,
    params,
):

    client, provider, engine = api

    booking_id = prepare_booking_events(
        client,
        provider,
        engine,
    )

    response = client.get(
        booking_events_url(booking_id),
        params=params,
    )

    assert_error(
        response,
        422,
        "validation_error",
    )


# 18. Swagger API 規格

@pytest.mark.contract
def test_booking_events_api_openapi(api):

    client, provider, engine = api

    response = client.get("/openapi.json")

    assert response.status_code == 200

    path = (
        "/api/v1/admin/bookings/"
        "{booking_id}/events"
    )

    operation = response.json()["paths"][path]["get"]

    assert "requestBody" not in operation

    assert {
        "200",
        "401",
        "403",
        "404",
        "422",
        "503",
    }.issubset(
        operation["responses"]
    )

    schema = (
        operation["responses"]["200"]
        ["content"]["application/json"]
        ["schema"]
    )

    assert schema["type"] == "array"

    assert schema["items"]["$ref"] == (
        "#/components/schemas/RentalEventRead"
    )


# 19. 實際借出及歸還 API 產生的事件

def test_booking_events_api_checkout_and_return(
    api,
    monkeypatch,
):

    client, provider, engine = api

    booking_id = prepare_checkout_booking(
        client,
        provider,
        engine,
        monkeypatch,
    )

    provider.identity = make_owner()

    checkout = client.post(
        f"{BASE_URL}/{booking_id}/checkout"
    )

    assert checkout.status_code == 200

    returned = client.post(
        f"{BASE_URL}/{booking_id}/return"
    )

    assert returned.status_code == 200

    response = client.get(
        booking_events_url(booking_id)
    )

    assert response.status_code == 200

    data = response.json()

    assert [
        event["event_type"]
        for event in data
    ] == [
        "checked_out",
        "returned",
    ]

    assert (
        data[0]["rental_id"]
        == data[1]["rental_id"]
    )

    assert (
        data[0]["unit_id"]
        == data[1]["unit_id"]
    )

    assert "操作人員 ID" in data[0]["notes"]

    assert "操作人員 ID" in data[1]["notes"]



# 20. 實際取消 API 產生的事件

def test_booking_events_api_cancel_event(api):

    client, provider, engine = api

    # 指定建立訂單的使用者

    customer_number = 1

    booking = create_booking(
        client,
        provider,
        number=customer_number,
    )

    booking_id = booking["booking_id"]

    # 切換成原本建立訂單的 Customer

    provider.identity = make_identity(
        number=customer_number,
        role=UserRole.CUSTOMER,
    )

    # 使用訂單所有者身分取消訂單

    canceled = client.post(
        f"/api/v1/bookings/{booking_id}/cancel"
    )

    assert canceled.status_code == 200, canceled.text

    # 切換成具有查詢權限的管理員

    provider.identity = make_admin()

    response = client.get(
        booking_events_url(booking_id)
    )

    assert response.status_code == 200

    data = response.json()

    assert len(data) == 1

    assert data[0]["event_type"] == "canceled"

    assert data[0]["booking_id"] == booking_id

    assert count_booking_events(
        engine,
        booking_id,
    ) == 1


def test_admin_overview_counts_taipei_day_and_limits_results_by_permission(api, monkeypatch):
    from app.models import Alert

    client, provider, engine = api
    pickup = create_booking(client, provider, quantity=2)
    returning = create_booking(client, provider, number=2)
    tomorrow = create_booking(client, provider, number=3)
    with Session(engine) as db:
        db.get(Booking, pickup["booking_id"]).created_at = datetime(2030, 1, 9, 15, 59)
        db.get(Booking, returning["booking_id"]).created_at = datetime(2030, 1, 9, 16)
        db.get(Booking, tomorrow["booking_id"]).created_at = datetime(2030, 1, 10, 16)
        for booking, status in [(pickup, "confirmed"), (returning, "checked_out"), (tomorrow, "confirmed")]:
            db.get(Booking, booking["booking_id"]).status = "confirmed"
            for item in booking["rentals"]:
                rental = db.get(Rental, item["rental_id"])
                rental.status = status
                if booking is returning:
                    rental.start_at = datetime(2030, 1, 9, 10)
                    rental.end_at = datetime(2030, 1, 9, 16)
                elif booking is tomorrow:
                    rental.start_at = datetime(2030, 1, 10, 16)
        db.add_all([
            Alert(unit_id=index, alert_type="damage", severity="low", status=status, message="測試異常")
            for index, status in enumerate(["open", "investigating", "resolved"], 1)
        ])
        db.commit()

    monkeypatch.setattr(availability_service, "utc_now", lambda: datetime(2030, 1, 10, 1))
    path = "/api/v1/admin/overview"
    provider.identity = make_owner()
    response = client.get(path)
    assert response.status_code == 200
    data = response.json()
    assert data["date"] == "2030-01-10"
    assert data["pending_pickups"] == 1
    assert data["pending_returns"] == 1
    assert data["pending_alerts"] == 2
    alert_page = client.get("/api/v1/alerts", params={"unresolved": "true", "limit": 1}).json()
    assert alert_page["total"] == data["pending_alerts"]
    assert [item["status"] for item in alert_page["items"]] == ["investigating"]
    next_page = client.get("/api/v1/alerts", params={
        "unresolved": "true", "limit": 1, "cursor": alert_page["next_cursor"],
    }).json()
    assert next_page["total"] == data["pending_alerts"]
    assert [item["status"] for item in next_page["items"]] == ["open"]
    assert next_page["next_cursor"] is None
    assert [row["orders"] for row in data["order_trend"]] == [0, 0, 0, 0, 0, 1, 1]
    assert data["order_trend"][-1]["date"] == data["date"]
    for task, expected in [("pickup", pickup), ("return", returning)]:
        filtered = client.get(BASE_URL, params={"today_task": task})
        assert filtered.status_code == 200
        assert [row["booking_id"] for row in filtered.json()] == [expected["booking_id"]]
    assert client.get(BASE_URL, params={"today_task": "unknown"}).status_code == 422

    provider.identity = make_admin()
    assert client.get(path).json()["pending_alerts"] is None
    provider.identity = make_identity(role=UserRole.ADMIN, permissions=["view_risks"])
    risk_only = client.get(path).json()
    assert risk_only["pending_alerts"] == 2
    assert risk_only["pending_pickups"] is None
    assert risk_only["pending_returns"] is None
    assert risk_only["order_trend"] is None
    provider.identity = make_identity()
    assert client.get(path).status_code == 403


@pytest.mark.parametrize("task,rental_status", [("pickup", "confirmed"), ("return", "checked_out")])
def test_today_task_list_sorts_by_earliest_matching_time_before_pagination(api, monkeypatch, task, rental_status):
    client, provider, engine = api
    later = create_booking(client, provider)
    earlier = create_booking(client, provider, number=2, quantity=2)
    with Session(engine) as db:
        for booking, hours in [(later, [9]), (earlier, [10, 8])]:
            db.get(Booking, booking["booking_id"]).status = "confirmed"
            for item, hour in zip(booking["rentals"], hours, strict=True):
                rental = db.get(Rental, item["rental_id"])
                scheduled_at = datetime(2030, 1, 10, hour)
                rental.status = rental_status
                rental.start_at = scheduled_at if task == "pickup" else scheduled_at - timedelta(days=1)
                rental.end_at = scheduled_at + timedelta(days=1) if task == "pickup" else scheduled_at
        db.commit()

    monkeypatch.setattr(availability_service, "utc_now", lambda: datetime(2030, 1, 10, 1))
    for offset, booking, hour in [(0, earlier, 8), (1, later, 9)]:
        response = client.get(BASE_URL, params={"today_task": task, "limit": 1, "offset": offset})
        assert response.status_code == 200
        (row,) = response.json()
        assert row["booking_id"] == booking["booking_id"]
        assert row["task_scheduled_at"] == f"2030-01-10T{hour:02}:00:00Z"
