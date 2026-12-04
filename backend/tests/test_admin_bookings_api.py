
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
    Rental,
    RentalEvent,
    User,
)

from app.services import availability_service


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
        external_user_id=f"external-user-{number}",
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
        (UserRole.ADMIN, ["manage_equipment_units"]),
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

        assert "external_user_id" not in data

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

        assert user_count == 1
