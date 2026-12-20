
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
)

from app.services import availability_service

from accounts import account_id, seed_accounts


NOW = datetime(2030, 1, 1, 0, 0)

START = "2030-01-10T10:00:00+08:00"

END = "2030-01-12T10:00:00+08:00"

BASE_URL = "/api/v1/bookings"


# 建立測試身分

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


# 測試專用身分驗證服務

class MockAuthProvider(AuthProvider):

    def __init__(self, identity):

        self.identity = identity

    def authenticate(self, request):

        return self.identity


# 建立測試資料庫與 API Client

@pytest.fixture
def api(tmp_path, monkeypatch):

    database_path = tmp_path / "bookings_api.db"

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
                name="Hidden Camera",
                category="Camera",
                daily_rate=800,
                description="Hidden test camera",
                is_listed=False,
            ),
        ])

        db.flush()

        for number in range(1, 4):

            db.add(
                EquipmentUnit(
                    equipment_id=1,
                    asset_tag=f"CAM-{number:03d}",
                    unit_status="available",
                )
            )

        db.add(
            EquipmentUnit(
                equipment_id=2,
                asset_tag="HIDDEN-001",
                unit_status="available",
            )
        )

        db.commit()

    provider = MockAuthProvider(
        make_identity()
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


# 建立預約請求資料

def make_payload(
    equipment_id=1,
    quantity=1,
    start_at=START,
    end_at=END,
):

    return {
        "items": [
            {
                "equipment_id": equipment_id,
                "quantity": quantity,
                "start_at": start_at,
                "end_at": end_at,
            }
        ]
    }


# 送出建立預約請求

def create_booking(client, quantity=1):

    response = client.post(
        BASE_URL,
        json=make_payload(quantity=quantity),
    )

    assert response.status_code == 201

    return response.json()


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
    rental_status,
):

    with Session(engine) as db:

        booking = db.get(
            Booking,
            booking_id,
        )

        booking.status = booking_status

        rentals = db.scalars(
            select(Rental).where(
                Rental.booking_id == booking_id
            )
        ).all()

        for rental in rentals:

            rental.status = rental_status

        db.commit()


# 建立預約 API 測試

@pytest.mark.contract
def test_create_booking_returns_201(api):

    client, _, _ = api

    booking = create_booking(client)

    assert booking["status"] == "pending_payment"

    assert booking["total_amount"] == 1200

    assert len(booking["rentals"]) == 1


@pytest.mark.contract
def test_create_booking_response_fields(api):

    client, _, _ = api

    booking = create_booking(client)

    assert set(booking) == {
        "booking_id",
        "booking_number",
        "total_amount",
        "status",
        "payment_deadline_at",
        "created_at",
        "rentals",
    }

    assert set(booking["rentals"][0]) == {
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
    }


def test_create_multiple_units(api):

    client, _, _ = api

    booking = create_booking(
        client,
        quantity=3,
    )

    assert booking["total_amount"] == 3600

    assert len(booking["rentals"]) == 3


def test_booking_persisted(api):

    client, _, engine = api

    booking = create_booking(client)

    with Session(engine) as db:

        stored = db.get(
            Booking,
            booking["booking_id"],
        )

        assert stored is not None

        assert stored.total_amount == 1200


def test_insufficient_inventory(api):

    client, _, _ = api

    response = client.post(
        BASE_URL,
        json=make_payload(quantity=4),
    )

    assert_error(
        response,
        409,
        "insufficient_inventory",
    )


def test_overlapping_booking_rejected(api):

    client, provider, _ = api

    create_booking(
        client,
        quantity=3,
    )

    provider.identity = make_identity(2)

    response = client.post(
        BASE_URL,
        json=make_payload(),
    )

    assert_error(
        response,
        409,
        "insufficient_inventory",
    )


@pytest.mark.parametrize(
    "equipment_id",
    [2, 999999],
)
def test_missing_or_hidden_equipment(
    api,
    equipment_id,
):

    client, _, _ = api

    response = client.post(
        BASE_URL,
        json=make_payload(
            equipment_id=equipment_id
        ),
    )

    assert_error(
        response,
        404,
        "equipment_not_found",
    )


# 請求資料驗證

@pytest.mark.contract
@pytest.mark.parametrize(
    "quantity",
    [0, -1, 1001, True, "2", 1.5],
)
def test_invalid_quantity(api, quantity):

    client, _, _ = api

    response = client.post(
        BASE_URL,
        json=make_payload(
            quantity=quantity
        ),
    )

    assert_error(
        response,
        422,
        "validation_error",
    )


@pytest.mark.parametrize(
    "equipment_id",
    [0, -1, True, "1", 2**63],
)
def test_invalid_equipment_id(
    api,
    equipment_id,
):

    client, _, _ = api

    response = client.post(
        BASE_URL,
        json=make_payload(
            equipment_id=equipment_id
        ),
    )

    assert_error(response, 422)


@pytest.mark.parametrize(
    "start_at, end_at",
    [
        (END, START),
        (START, START),
        ("2030-01-10T10:00:00", END),
        (START, "2030-01-12T10:00:00"),
        ("invalid-date", END),
    ],
)
def test_invalid_rental_period(
    api,
    start_at,
    end_at,
):

    client, _, _ = api

    response = client.post(
        BASE_URL,
        json=make_payload(
            start_at=start_at,
            end_at=end_at,
        ),
    )

    assert_error(response, 422)


def test_past_start_time(api):

    client, _, _ = api

    response = client.post(
        BASE_URL,
        json=make_payload(
            start_at="2029-12-30T10:00:00+08:00",
        ),
    )

    assert_error(
        response,
        422,
        "rental_start_in_past",
    )


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"items": []},
        {"items": None},
        {"items": "invalid"},
    ],
)
def test_invalid_booking_body(api, payload):

    client, _, _ = api

    response = client.post(
        BASE_URL,
        json=payload,
    )

    assert_error(response, 422)


@pytest.mark.security
@pytest.mark.parametrize(
    "field, value",
    [
        ("user_id", 999),
        ("total_amount", 1),
        ("status", "confirmed"),
        ("payment_deadline_at", START),
    ],
)
def test_protected_booking_fields(
    api,
    field,
    value,
):

    client, _, engine = api

    payload = make_payload()

    payload[field] = value

    response = client.post(
        BASE_URL,
        json=payload,
    )

    assert_error(response, 422)

    with Session(engine) as db:

        count = db.scalar(
            select(func.count(Booking.booking_id))
        )

        assert count == 0


@pytest.mark.security
@pytest.mark.parametrize(
    "field, value",
    [
        ("unit_id", 999),
        ("daily_rate", 1),
        ("rental_amount", 1),
        ("status", "confirmed"),
    ],
)
def test_protected_rental_fields(
    api,
    field,
    value,
):

    client, _, _ = api

    payload = make_payload()

    payload["items"][0][field] = value

    response = client.post(
        BASE_URL,
        json=payload,
    )

    assert_error(response, 422)


def test_duplicate_equipment_items(api):

    client, _, _ = api

    payload = make_payload()

    payload["items"].append(
        payload["items"][0].copy()
    )

    response = client.post(
        BASE_URL,
        json=payload,
    )

    assert_error(response, 422)


# 個人訂單列表 API

@pytest.mark.contract
def test_empty_my_bookings(api):

    client, _, _ = api

    response = client.get(
        f"{BASE_URL}/me"
    )

    assert response.status_code == 200

    assert response.json() == []


def test_list_my_bookings(api):

    client, _, _ = api

    booking = create_booking(client)

    response = client.get(
        f"{BASE_URL}/me"
    )

    assert response.status_code == 200

    results = response.json()

    assert len(results) == 1

    assert (
        results[0]["booking_id"]
        == booking["booking_id"]
    )

    assert results[0]["rental_count"] == 1
    assert results[0]["rebook_equipment_id"] == booking["rentals"][0]["equipment_id"]
    assert results[0]["payment_deadline_at"] == booking["payment_deadline_at"]
    assert results[0]["next_pickup_at"] is None
    assert results[0]["next_return_at"] is None


@pytest.mark.parametrize("rental_status,pickup,returning", [
    ("confirmed", True, False),
    ("checked_out", False, True),
    ("returned", False, False),
])
def test_my_booking_summary_shows_pending_pickup_or_return(api, rental_status, pickup, returning):
    client, _, engine = api
    booking = create_booking(client)
    with Session(engine) as db:
        db.get(Booking, booking["booking_id"]).status = "confirmed"
        db.get(Rental, booking["rentals"][0]["rental_id"]).status = rental_status
        db.commit()

    response = client.get(f"{BASE_URL}/me")
    assert response.status_code == 200
    row = response.json()[0]
    assert row["next_pickup_at"] == (booking["rentals"][0]["start_at"] if pickup else None)
    assert row["next_return_at"] == (booking["rentals"][0]["end_at"] if returning else None)


@pytest.mark.security
def test_list_excludes_other_users(api):

    client, provider, _ = api

    first = create_booking(client)

    provider.identity = make_identity(2)

    second = create_booking(client)

    response = client.get(
        f"{BASE_URL}/me"
    )

    results = response.json()

    assert response.status_code == 200

    assert len(results) == 1

    assert (
        results[0]["booking_id"]
        == second["booking_id"]
    )

    assert (
        results[0]["booking_id"]
        != first["booking_id"]
    )


def test_my_bookings_pagination(api):

    client, _, _ = api

    first = create_booking(client)

    create_booking(client)

    response = client.get(
        f"{BASE_URL}/me",
        params={
            "limit": 1,
            "offset": 1,
        },
    )

    assert response.status_code == 200

    results = response.json()

    assert len(results) == 1

    assert (
        results[0]["booking_id"]
        == first["booking_id"]
    )


@pytest.mark.parametrize(
    "params",
    [
        {"limit": 0},
        {"limit": 101},
        {"offset": -1},
        {"offset": 2**63},
        {"limit": "invalid"},
    ],
)
def test_invalid_pagination(api, params):

    client, _, _ = api

    response = client.get(
        f"{BASE_URL}/me",
        params=params,
    )

    assert_error(response, 422)


# 個人訂單明細 API

@pytest.mark.contract
def test_get_booking_detail(api):

    client, _, _ = api

    booking = create_booking(client)

    booking_id = booking["booking_id"]

    response = client.get(
        f"{BASE_URL}/{booking_id}"
    )

    assert response.status_code == 200

    assert response.json() == booking


@pytest.mark.security
def test_other_user_detail_denied(api):

    client, provider, _ = api

    booking = create_booking(client)

    provider.identity = make_identity(2)

    booking_id = booking["booking_id"]

    response = client.get(
        f"{BASE_URL}/{booking_id}"
    )

    assert_error(
        response,
        404,
        "booking_not_found",
    )


def test_missing_booking_detail(api):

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
    [0, -1, "invalid", 2**63],
)
def test_invalid_booking_id(api, booking_id):

    client, _, _ = api

    response = client.get(
        f"{BASE_URL}/{booking_id}"
    )

    assert_error(response, 422)


def test_expired_booking_display(api, monkeypatch):

    client, _, _ = api

    booking = create_booking(client)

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


# 取消預約 API

@pytest.mark.contract
def test_cancel_booking(api):

    client, _, _ = api

    booking = create_booking(client)

    booking_id = booking["booking_id"]

    response = client.post(
        f"{BASE_URL}/{booking_id}/cancel"
    )

    assert response.status_code == 200

    data = response.json()

    assert data["status"] == "canceled"

    assert data["rentals"][0]["status"] == "canceled"


def test_repeated_cancel(api):

    client, _, engine = api

    booking = create_booking(client)

    booking_id = booking["booking_id"]

    for _ in range(3):

        response = client.post(
            f"{BASE_URL}/{booking_id}/cancel"
        )

        assert response.status_code == 200

        assert response.json()["status"] == "canceled"

    with Session(engine) as db:

        count = db.scalar(
            select(func.count(RentalEvent.event_id))
            .where(
                RentalEvent.event_type == "canceled"
            )
        )

        assert count == 1


def test_cancel_releases_units(api):

    client, provider, _ = api

    booking = create_booking(
        client,
        quantity=3,
    )

    booking_id = booking["booking_id"]

    response = client.post(
        f"{BASE_URL}/{booking_id}/cancel"
    )

    assert response.status_code == 200

    provider.identity = make_identity(2)

    second = create_booking(
        client,
        quantity=3,
    )

    assert second["status"] == "pending_payment"


def test_confirmed_booking_cancel_request(api):

    client, _, engine = api

    booking = create_booking(client)

    booking_id = booking["booking_id"]

    set_status(
        engine,
        booking_id,
        "confirmed",
        "confirmed",
    )

    response = client.post(
        f"{BASE_URL}/{booking_id}/cancel"
    )

    assert response.status_code == 200

    data = response.json()

    assert data["status"] == "cancel_requested"

    assert data["rentals"][0]["status"] == "confirmed"


def test_checked_out_booking_cannot_cancel(api):

    client, _, engine = api

    booking = create_booking(client)

    booking_id = booking["booking_id"]

    set_status(
        engine,
        booking_id,
        "confirmed",
        "checked_out",
    )

    response = client.post(
        f"{BASE_URL}/{booking_id}/cancel"
    )

    assert_error(
        response,
        409,
        "booking_already_started",
    )


@pytest.mark.security
def test_other_user_cancel_denied(api):

    client, provider, engine = api

    booking = create_booking(client)

    booking_id = booking["booking_id"]

    provider.identity = make_identity(2)

    response = client.post(
        f"{BASE_URL}/{booking_id}/cancel"
    )

    assert_error(
        response,
        404,
        "booking_not_found",
    )

    with Session(engine) as db:

        stored = db.get(
            Booking,
            booking_id,
        )

        assert stored.status == "pending_payment"


def test_cancel_missing_booking(api):

    client, _, _ = api

    response = client.post(
        f"{BASE_URL}/999999/cancel"
    )

    assert_error(
        response,
        404,
        "booking_not_found",
    )


# 共用身分驗證測試

@pytest.mark.security
@pytest.mark.parametrize(
    "method, path",
    [
        ("POST", BASE_URL),
        ("GET", f"{BASE_URL}/me"),
        ("GET", f"{BASE_URL}/1"),
        ("POST", f"{BASE_URL}/1/cancel"),
    ],
)
def test_unauthenticated_request(
    api,
    method,
    path,
):

    client, provider, _ = api

    provider.identity = None

    if path == BASE_URL:

        response = client.request(
            method,
            path,
            json=make_payload(),
        )

    else:

        response = client.request(
            method,
            path,
        )

    assert_error(response, 401)


@pytest.mark.security
@pytest.mark.parametrize(
    "method, path",
    [
        ("POST", BASE_URL),
        ("GET", f"{BASE_URL}/me"),
        ("GET", f"{BASE_URL}/1"),
        ("POST", f"{BASE_URL}/1/cancel"),
    ],
)
def test_inactive_account(
    api,
    method,
    path,
):

    client, provider, _ = api

    provider.identity = make_identity(
        is_active=False
    )

    if path == BASE_URL:

        response = client.request(
            method,
            path,
            json=make_payload(),
        )

    else:

        response = client.request(
            method,
            path,
        )

    assert_error(response, 403)


@pytest.mark.security
@pytest.mark.parametrize(
    "role",
    [
        UserRole.ADMIN,
        UserRole.OWNER,
    ],
)
def test_non_customer_cannot_create(
    api,
    role,
):

    client, provider, _ = api

    provider.identity = make_identity(
        role=role
    )

    response = client.post(
        BASE_URL,
        json=make_payload(),
    )

    assert_error(response, 403)


@pytest.mark.security
@pytest.mark.parametrize(
    "method, path",
    [
        ("POST", BASE_URL),
        ("GET", f"{BASE_URL}/me"),
        ("GET", f"{BASE_URL}/1"),
        ("POST", f"{BASE_URL}/1/cancel"),
    ],
)
def test_authentication_unavailable(
    api,
    method,
    path,
):

    client, _, _ = api

    app.dependency_overrides[get_auth_provider] = (
        lambda: UnavailableAuthProvider()
    )

    if path == BASE_URL:

        response = client.request(
            method,
            path,
            json=make_payload(),
        )

    else:

        response = client.request(
            method,
            path,
        )

    assert_error(
        response,
        503,
        "authentication_unavailable",
    )


@pytest.mark.security
def test_fake_headers_cannot_bypass_auth(api):

    client, _, _ = api

    app.dependency_overrides.pop(
        get_auth_provider,
        None,
    )

    response = client.get(
        f"{BASE_URL}/me",
        headers={
            "X-User-Id": "1",
            "X-Role": "Owner",
            "X-Username": "fake-user",
        },
    )

    assert_error(
        response,
        503,
        "authentication_unavailable",
    )


@pytest.mark.contract
@pytest.mark.parametrize("start_clock,end_clock,hours,unit_amount", [
    ("12:00", "13:00", 1, 42),
    ("12:25", "13:40", 2, 83),
])
def test_hourly_quote_matches_booking_customer_and_admin_api(api, start_clock, end_clock, hours, unit_amount):
    client, provider, engine = api
    with Session(engine) as db:
        db.get(Equipment, 1).daily_rate = 1000
        db.commit()
    start = f"2030-01-10T{start_clock}:00+08:00"
    end = f"2030-01-10T{end_clock}:00+08:00"
    query = {"start_at": start, "end_at": end, "quantity": 2}
    quote = client.get("/api/v1/equipment/1/availability", params=query)
    assert quote.status_code == 200
    assert quote.json()["rental_hours"] == hours
    assert quote.json()["estimated_unit_amount"] == unit_amount
    created = client.post(BASE_URL, json=make_payload(quantity=2, start_at=start, end_at=end))
    assert created.status_code == 201
    booking = created.json()
    assert booking["total_amount"] == quote.json()["estimated_total_amount"] == unit_amount * 2
    assert all(r["rental_hours"] == hours and r["rental_amount"] == unit_amount for r in booking["rentals"])
    bid = booking["booking_id"]
    assert client.get(f"{BASE_URL}/{bid}").json() == booking
    provider.identity = make_identity(2, UserRole.OWNER)
    admin = client.get(f"/api/v1/admin/bookings/{bid}")
    assert admin.status_code == 200
    assert admin.json()["total_amount"] == unit_amount * 2
    assert all(r["rental_hours"] == hours and r["rental_amount"] == unit_amount for r in admin.json()["rentals"])


@pytest.mark.contract
def test_subminute_api_requests_rejected(api):
    client, _, _ = api
    start = "2030-01-10T10:30:00+08:00"
    end = "2030-01-10T11:30:01+08:00"
    quote = client.get("/api/v1/equipment/1/availability", params={"start_at": start, "end_at": end})
    assert_error(quote, 422, "rental_hour_required")
    result = client.post(BASE_URL, json=make_payload(start_at=start, end_at=end))
    assert_error(result, 422, "rental_hour_required")
