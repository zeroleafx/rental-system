
from datetime import datetime, timedelta
from uuid import uuid4

import pytest

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.database import Base, get_db, make_engine
from app.main import app

from app.models import (
    Booking,
    Equipment,
    EquipmentUnit,
    Rental,
    Role,
    User,
)

from app.services import availability_service


BASE_URL = "/api/v1/equipment"

NOW = datetime(2030, 1, 1, 0, 0)

START = datetime(2030, 1, 10, 2, 0)
END = datetime(2030, 1, 12, 2, 0)

DEFAULT_PARAMS = {
    "start_at": "2030-01-10T10:00:00+08:00",
    "end_at": "2030-01-12T10:00:00+08:00",
    "quantity": 1,
}


@pytest.fixture
def engine(tmp_path, monkeypatch):

    test_engine = make_engine(
        f"sqlite:///{tmp_path / 'availability_api.db'}"
    )

    Base.metadata.create_all(test_engine)

    monkeypatch.setattr(
        availability_service,
        "utc_now",
        lambda: NOW,
    )

    with Session(test_engine) as db:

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
                description="Unlisted camera",
                is_listed=False,
            ),
        ])

        role = Role(name="Customer")

        db.add(role)
        db.flush()

        user = User(
            id=1,
            username="availability_private_user",
            password_hash=None,
            role_id=role.id,
            is_active=True,
        )

        db.add(user)
        db.commit()

    yield test_engine

    test_engine.dispose()


@pytest.fixture
def client(engine):

    def override_get_db():

        with Session(engine) as db:

            yield db

    original_overrides = app.dependency_overrides.copy()

    app.dependency_overrides[get_db] = override_get_db

    try:

        with TestClient(app) as test_client:

            yield test_client

    finally:

        app.dependency_overrides.clear()

        app.dependency_overrides.update(
            original_overrides
        )


def add_unit(
    engine,
    asset_tag="CAM-001",
    status="available",
    equipment_id=1,
):

    with Session(engine) as db:

        unit = EquipmentUnit(
            equipment_id=equipment_id,
            asset_tag=asset_tag,
            unit_status=status,
        )

        db.add(unit)
        db.commit()
        db.refresh(unit)

        return unit.unit_id


def add_rental(
    engine,
    unit_id,
    start_at=START,
    end_at=END,
    booking_status="confirmed",
    rental_status="confirmed",
    payment_deadline_at=None,
):

    with Session(engine) as db:

        booking = Booking(
            booking_number=f"PRIVATE-{uuid4().hex}",
            user_id=1,
            total_amount=1200,
            status=booking_status,
            payment_deadline_at=payment_deadline_at,
        )

        db.add(booking)
        db.flush()

        rental = Rental(
            booking_id=booking.booking_id,
            unit_id=unit_id,
            daily_rate_at_booking=600,
            start_at=start_at,
            end_at=end_at,
            rental_days=2,
            rental_amount=1200,
            status=rental_status,
        )

        db.add(rental)
        db.commit()

        return booking.booking_id


def query_availability(
    client,
    equipment_id=1,
    **params,
):

    query_params = DEFAULT_PARAMS.copy()

    query_params.update(params)

    return client.get(
        f"{BASE_URL}/{equipment_id}/availability",
        params=query_params,
    )


@pytest.mark.contract
def test_availability_response_format(client, engine):

    add_unit(engine)

    response = query_availability(client)

    assert response.status_code == 200

    data = response.json()

    assert set(data.keys()) == {
        "equipment_id",
        "start_at",
        "end_at",
        "total_units",
        "available_quantity",
        "requested_quantity",
        "can_rent",
        "rental_days",
        "rental_hours",
        "estimated_unit_amount",
        "daily_rate",
        "estimated_total_amount",
    }

    assert data["equipment_id"] == 1
    assert data["total_units"] == 1
    assert data["available_quantity"] == 1
    assert data["requested_quantity"] == 1
    assert data["can_rent"] is True
    assert data["rental_days"] == 2
    assert data["daily_rate"] == 600
    assert data["estimated_total_amount"] == 1200


@pytest.mark.contract
def test_no_inventory_api(client):

    response = query_availability(client)

    assert response.status_code == 200

    data = response.json()

    assert data["total_units"] == 0
    assert data["available_quantity"] == 0
    assert data["can_rent"] is False


@pytest.mark.contract
def test_default_quantity(client, engine):

    add_unit(engine)

    response = client.get(
        f"{BASE_URL}/1/availability",
        params={
            "start_at": DEFAULT_PARAMS["start_at"],
            "end_at": DEFAULT_PARAMS["end_at"],
        },
    )

    assert response.status_code == 200

    assert response.json()["requested_quantity"] == 1


@pytest.mark.contract
def test_insufficient_inventory_api(client, engine):

    add_unit(engine)

    response = query_availability(
        client,
        quantity=2,
    )

    assert response.status_code == 200

    data = response.json()

    assert data["available_quantity"] == 1
    assert data["requested_quantity"] == 2
    assert data["can_rent"] is False
    assert data["estimated_total_amount"] == 2400


@pytest.mark.contract
def test_mixed_inventory_api(client, engine):

    add_unit(engine, "CAM-001", "available")
    add_unit(engine, "CAM-002", "maintenance")
    add_unit(engine, "CAM-003", "retired")

    response = query_availability(client)

    assert response.status_code == 200

    data = response.json()

    assert data["total_units"] == 3
    assert data["available_quantity"] == 1


@pytest.mark.contract
def test_overlapping_booking_api(client, engine):

    unit_id = add_unit(engine)

    add_rental(engine, unit_id)

    response = query_availability(client)

    assert response.status_code == 200

    assert response.json()["available_quantity"] == 0
    assert response.json()["can_rent"] is False


@pytest.mark.contract
def test_adjacent_booking_api(client, engine):

    unit_id = add_unit(engine)

    add_rental(
        engine,
        unit_id,
        start_at=START - timedelta(days=2),
        end_at=START,
    )

    response = query_availability(client)

    assert response.status_code == 200

    assert response.json()["available_quantity"] == 1


@pytest.mark.contract
def test_pending_payment_api(client, engine):

    unit_id = add_unit(engine)

    add_rental(
        engine,
        unit_id,
        booking_status="pending_payment",
        rental_status="pending",
        payment_deadline_at=NOW + timedelta(minutes=15),
    )

    response = query_availability(client)

    assert response.status_code == 200

    assert response.json()["available_quantity"] == 0


@pytest.mark.contract
def test_expired_payment_api(client, engine):

    unit_id = add_unit(engine)

    booking_id = add_rental(
        engine,
        unit_id,
        booking_status="pending_payment",
        rental_status="pending",
        payment_deadline_at=NOW - timedelta(minutes=1),
    )

    response = query_availability(client)

    assert response.status_code == 200

    assert response.json()["available_quantity"] == 1

    # 查詢 API 不應修改訂單資料

    with Session(engine) as db:

        booking = db.get(Booking, booking_id)

        assert booking.status == "pending_payment"


@pytest.mark.contract
def test_overdue_rental_api(client, engine):

    unit_id = add_unit(engine)

    add_rental(
        engine,
        unit_id,
        start_at=NOW - timedelta(days=3),
        end_at=NOW - timedelta(days=1),
        rental_status="checked_out",
    )

    response = query_availability(client)

    assert response.status_code == 200

    assert response.json()["available_quantity"] == 0


@pytest.mark.contract
def test_timezone_conversion_api(client):

    response = query_availability(client)

    assert response.status_code == 200

    data = response.json()

    start_at = datetime.fromisoformat(data["start_at"])
    end_at = datetime.fromisoformat(data["end_at"])

    assert start_at.utcoffset() == timedelta(0)
    assert end_at.utcoffset() == timedelta(0)

    assert start_at.replace(tzinfo=None) == START
    assert end_at.replace(tzinfo=None) == END


@pytest.mark.contract
def test_equivalent_timezones_api(client, engine):

    unit_id = add_unit(engine)

    add_rental(engine, unit_id)

    taiwan_response = query_availability(client)

    utc_response = query_availability(
        client,
        start_at="2030-01-10T02:00:00Z",
        end_at="2030-01-12T02:00:00Z",
    )

    assert taiwan_response.status_code == 200
    assert utc_response.status_code == 200

    assert taiwan_response.json() == utc_response.json()


@pytest.mark.contract
@pytest.mark.parametrize(
    "end_at,expected_days,expected_hours",
    [
        ("2030-01-10T11:00:00+08:00", 1, 1),
        ("2030-01-11T10:00:00+08:00", 1, 24),
        ("2030-01-11T11:00:00+08:00", 2, 25),
        ("2030-01-12T10:00:00+08:00", 2, 48),
        ("2030-01-12T11:00:00+08:00", 3, 49),
    ],
)
def test_price_calculation_api(
    client,
    end_at,
    expected_days,
    expected_hours,
):

    response = query_availability(
        client,
        end_at=end_at,
        quantity=2,
    )

    assert response.status_code == 200

    data = response.json()

    assert data["rental_days"] == expected_days
    assert data["rental_hours"] == expected_hours
    assert data["estimated_unit_amount"] == expected_hours * 25

    assert data["estimated_total_amount"] == (
        expected_hours * 25 * 2
    )


@pytest.mark.contract
@pytest.mark.parametrize(
    "equipment_id",
    [2, 999],
)
def test_missing_or_hidden_equipment_api(
    client,
    equipment_id,
):

    response = query_availability(
        client,
        equipment_id=equipment_id,
    )

    assert response.status_code == 404

    assert response.json()["error_code"] == (
        "equipment_not_found"
    )


@pytest.mark.contract
@pytest.mark.parametrize(
    "equipment_id",
    ["0", "-1", "invalid", str(2**63)],
)
def test_invalid_equipment_id_api(
    client,
    equipment_id,
):

    response = query_availability(
        client,
        equipment_id=equipment_id,
    )

    assert response.status_code == 422


@pytest.mark.contract
@pytest.mark.parametrize(
    "quantity",
    [0, -1, 1001, "abc", "1.5"],
)
def test_invalid_quantity_api(client, quantity):

    response = query_availability(
        client,
        quantity=quantity,
    )

    assert response.status_code == 422


@pytest.mark.contract
@pytest.mark.parametrize(
    "start_at,end_at",
    [
        (
            "2030-01-10T10:00:00+08:00",
            "2030-01-10T10:00:00+08:00",
        ),
        (
            "2030-01-12T10:00:00+08:00",
            "2030-01-10T10:00:00+08:00",
        ),
        (
            "2030-01-10T10:00:00",
            "2030-01-12T10:00:00",
        ),
        (
            "invalid",
            "2030-01-12T10:00:00+08:00",
        ),
    ],
)
def test_invalid_time_api(
    client,
    start_at,
    end_at,
):

    response = query_availability(
        client,
        start_at=start_at,
        end_at=end_at,
    )

    assert response.status_code == 422

    assert set(response.json().keys()) == {
        "error_code",
        "message",
        "details",
    }


@pytest.mark.contract
def test_past_start_time_api(client):

    response = query_availability(
        client,
        start_at="2029-12-31T10:00:00Z",
    )

    assert response.status_code == 422

    assert response.json()["error_code"] == (
        "rental_start_in_past"
    )


@pytest.mark.contract
@pytest.mark.parametrize(
    "missing_field",
    ["start_at", "end_at"],
)
def test_missing_required_parameter(
    client,
    missing_field,
):

    params = DEFAULT_PARAMS.copy()

    params.pop(missing_field)

    response = client.get(
        f"{BASE_URL}/1/availability",
        params=params,
    )

    assert response.status_code == 422


@pytest.mark.contract
def test_unknown_query_parameter(client):

    response = query_availability(
        client,
        unknown_field="unexpected",
    )

    assert response.status_code == 422


@pytest.mark.security
def test_public_availability_without_login(client):

    response = query_availability(client)

    assert response.status_code == 200


@pytest.mark.security
def test_private_data_not_exposed(client, engine):

    unit_id = add_unit(
        engine,
        "PRIVATE-ASSET-001",
    )

    add_rental(engine, unit_id)

    response = query_availability(client)

    assert response.status_code == 200

    data = response.json()

    private_fields = {
        "user_id",
        "username",
        "external_user_id",
        "password_hash",
        "booking_id",
        "booking_number",
        "rental_id",
        "unit_id",
        "asset_tag",
    }

    assert private_fields.isdisjoint(data.keys())

    assert "PRIVATE-ASSET-001" not in response.text

    assert "availability_private_user" not in response.text

    assert "PRIVATE-" not in response.text


@pytest.mark.security
def test_hidden_equipment_not_disclosed(client, engine):

    add_unit(
        engine,
        "HIDDEN-CAM-001",
        equipment_id=2,
    )

    hidden_response = query_availability(
        client,
        equipment_id=2,
    )

    missing_response = query_availability(
        client,
        equipment_id=999,
    )

    assert hidden_response.status_code == 404
    assert missing_response.status_code == 404

    assert hidden_response.json() == missing_response.json()

    assert "HIDDEN-CAM-001" not in hidden_response.text
