
import pytest

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.auth.provider import (
    AuthProvider,
    get_auth_provider,
)

from app.auth.schemas import (
    AuthenticatedUser,
    UserRole,
)

from app.database import (
    Base,
    get_db,
    make_engine,
)

from app.main import app
from app.models import Equipment


BASE_URL = "/api/v1/equipment-units"


class MockAuthProvider(AuthProvider):

    def __init__(self, user):

        self.user = user

    def authenticate(self, request):

        return self.user


def make_identity(
    role=UserRole.OWNER,
    permissions=None,
):

    return AuthenticatedUser(
        external_user_id="test-user-001",
        username="test_user",
        role=role,
        is_active=True,
        permissions=frozenset(permissions or []),
    )


@pytest.fixture
def client(tmp_path):

    url = f"sqlite:///{tmp_path / 'units_api.db'}"

    engine = make_engine(url)

    Base.metadata.create_all(engine)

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
                name="Camera B",
                category="Camera",
                daily_rate=800,
                description="Test camera",
                is_listed=True,
            ),
        ])

        db.commit()

    def override_get_db():

        with Session(engine) as db:

            yield db

    original_overrides = app.dependency_overrides.copy()

    app.dependency_overrides[get_db] = override_get_db

    app.dependency_overrides[get_auth_provider] = (
        lambda: MockAuthProvider(make_identity())
    )

    try:

        with TestClient(app) as test_client:

            yield test_client

    finally:

        app.dependency_overrides.clear()

        app.dependency_overrides.update(
            original_overrides
        )

        engine.dispose()


def set_identity(identity):

    app.dependency_overrides[get_auth_provider] = (
        lambda: MockAuthProvider(identity)
    )


def create_unit(
    client,
    asset_tag="CAM-001",
    equipment_id=1,
):

    response = client.post(
        BASE_URL,
        json={
            "equipment_id": equipment_id,
            "asset_tag": asset_tag,
        },
    )

    assert response.status_code == 201

    return response.json()


@pytest.mark.contract
def test_create_unit_api(client):

    data = create_unit(client)

    assert set(data.keys()) == {
        "unit_id",
        "equipment_id",
        "asset_tag",
        "unit_status",
    }

    assert data["equipment_id"] == 1
    assert data["asset_tag"] == "CAM-001"
    assert data["unit_status"] == "available"


@pytest.mark.contract
def test_list_units_api(client):

    create_unit(client, "CAM-001")
    create_unit(client, "CAM-002")

    response = client.get(BASE_URL)

    assert response.status_code == 200
    assert len(response.json()) == 2


@pytest.mark.contract
def test_get_unit_api(client):

    unit = create_unit(client)

    response = client.get(
        f"{BASE_URL}/{unit['unit_id']}"
    )

    assert response.status_code == 200
    assert response.json() == unit


@pytest.mark.contract
def test_filter_equipment_id(client):

    create_unit(client, "CAM-001", 1)
    create_unit(client, "CAM-002", 2)

    response = client.get(
        BASE_URL,
        params={"equipment_id": 1},
    )

    assert response.status_code == 200
    assert len(response.json()) == 1

    assert response.json()[0]["asset_tag"] == "CAM-001"


@pytest.mark.contract
def test_filter_unit_status(client):

    unit = create_unit(client, "CAM-001")

    create_unit(client, "CAM-002")

    response = client.patch(
        f"{BASE_URL}/{unit['unit_id']}/status",
        json={"unit_status": "maintenance"},
    )

    assert response.status_code == 200

    response = client.get(
        BASE_URL,
        params={"unit_status": "maintenance"},
    )

    assert response.status_code == 200
    assert len(response.json()) == 1
    assert response.json()[0]["asset_tag"] == "CAM-001"


@pytest.mark.contract
def test_duplicate_asset_tag_api(client):

    create_unit(client)

    response = client.post(
        BASE_URL,
        json={
            "equipment_id": 2,
            "asset_tag": "CAM-001",
        },
    )

    assert response.status_code == 409

    assert response.json()["error_code"] == (
        "duplicate_asset_tag"
    )


@pytest.mark.contract
def test_missing_equipment_api(client):

    response = client.post(
        BASE_URL,
        json={
            "equipment_id": 999,
            "asset_tag": "CAM-001",
        },
    )

    assert response.status_code == 404


@pytest.mark.contract
def test_missing_unit_api(client):

    response = client.get(
        f"{BASE_URL}/999"
    )

    assert response.status_code == 404

    assert response.json()["error_code"] == (
        "equipment_unit_not_found"
    )


@pytest.mark.contract
@pytest.mark.parametrize(
    "payload",
    [
        {"equipment_id": 1, "asset_tag": ""},
        {"equipment_id": 1, "asset_tag": "   "},
        {"equipment_id": 1, "asset_tag": "A" * 101},
        {"equipment_id": 0, "asset_tag": "CAM-001"},
        {"equipment_id": True, "asset_tag": "CAM-001"},
        {"equipment_id": "1", "asset_tag": "CAM-001"},
        {"equipment_id": 2**63, "asset_tag": "CAM-001"},
        {"equipment_id": 1},
        {
            "equipment_id": 1,
            "asset_tag": "CAM-001",
            "unit_status": "retired",
        },
    ],
)
def test_invalid_create_payload(client, payload):

    response = client.post(
        BASE_URL,
        json=payload,
    )

    assert response.status_code == 422

    assert set(response.json().keys()) == {
        "error_code",
        "message",
        "details",
    }


@pytest.mark.contract
@pytest.mark.parametrize(
    "unit_id",
    ["0", "-1", "invalid", str(2**63)],
)
def test_invalid_unit_id(client, unit_id):

    response = client.get(
        f"{BASE_URL}/{unit_id}"
    )

    assert response.status_code == 422


@pytest.mark.contract
def test_invalid_status_api(client):

    unit = create_unit(client)

    response = client.patch(
        f"{BASE_URL}/{unit['unit_id']}/status",
        json={"unit_status": "checked_out"},
    )

    assert response.status_code == 422


@pytest.mark.contract
def test_status_update_api(client):

    unit = create_unit(client)

    response = client.patch(
        f"{BASE_URL}/{unit['unit_id']}/status",
        json={"unit_status": "maintenance"},
    )

    assert response.status_code == 200
    assert response.json()["unit_status"] == "maintenance"


@pytest.mark.contract
def test_inspection_required_api(client):

    unit = create_unit(client)

    response = client.patch(
        f"{BASE_URL}/{unit['unit_id']}/status",
        json={"unit_status": "maintenance"},
    )

    assert response.status_code == 200

    response = client.patch(
        f"{BASE_URL}/{unit['unit_id']}/status",
        json={"unit_status": "available"},
    )

    assert response.status_code == 409

    assert response.json()["error_code"] == (
        "inspection_required"
    )


@pytest.mark.security
def test_authentication_unavailable(client):

    app.dependency_overrides.pop(
        get_auth_provider,
        None,
    )

    response = client.get(BASE_URL)

    assert response.status_code == 503

    assert response.json()["error_code"] == (
        "authentication_unavailable"
    )


@pytest.mark.security
def test_unauthenticated_user(client):

    set_identity(None)

    response = client.get(BASE_URL)

    assert response.status_code == 401


@pytest.mark.security
@pytest.mark.parametrize(
    "method,path,payload",
    [
        ("GET", BASE_URL, None),
        ("GET", f"{BASE_URL}/1", None),
        (
            "POST",
            BASE_URL,
            {
                "equipment_id": 1,
                "asset_tag": "CAM-001",
            },
        ),
        (
            "PATCH",
            f"{BASE_URL}/1/status",
            {"unit_status": "retired"},
        ),
    ],
)
def test_customer_denied(
    client,
    method,
    path,
    payload,
):

    set_identity(
        make_identity(UserRole.CUSTOMER)
    )

    response = client.request(
        method,
        path,
        json=payload,
    )

    assert response.status_code == 403


@pytest.mark.security
def test_admin_without_permission(client):

    set_identity(
        make_identity(UserRole.ADMIN)
    )

    response = client.get(BASE_URL)

    assert response.status_code == 403


@pytest.mark.security
def test_admin_with_view_permission(client):

    set_identity(
        make_identity(
            UserRole.ADMIN,
            ["view_equipment_units"],
        )
    )

    response = client.get(BASE_URL)

    assert response.status_code == 200


@pytest.mark.security
def test_view_permission_cannot_create(client):

    set_identity(
        make_identity(
            UserRole.ADMIN,
            ["view_equipment_units"],
        )
    )

    response = client.post(
        BASE_URL,
        json={
            "equipment_id": 1,
            "asset_tag": "CAM-001",
        },
    )

    assert response.status_code == 403


@pytest.mark.security
def test_admin_with_create_permission(client):

    set_identity(
        make_identity(
            UserRole.ADMIN,
            ["manage_equipment_units"],
        )
    )

    create_unit(client)


@pytest.mark.security
def test_create_permission_cannot_update_status(client):

    unit = create_unit(client)

    set_identity(
        make_identity(
            UserRole.ADMIN,
            ["manage_equipment_units"],
        )
    )

    response = client.patch(
        f"{BASE_URL}/{unit['unit_id']}/status",
        json={"unit_status": "retired"},
    )

    assert response.status_code == 403


@pytest.mark.security
def test_admin_with_update_permission(client):

    unit = create_unit(client)

    set_identity(
        make_identity(
            UserRole.ADMIN,
            ["update_equipment_status"],
        )
    )

    response = client.patch(
        f"{BASE_URL}/{unit['unit_id']}/status",
        json={"unit_status": "retired"},
    )

    assert response.status_code == 200
    assert response.json()["unit_status"] == "retired"


@pytest.mark.security
def test_owner_has_all_permissions(client):

    set_identity(
        make_identity(UserRole.OWNER)
    )

    unit = create_unit(client)

    assert client.get(BASE_URL).status_code == 200

    assert client.get(
        f"{BASE_URL}/{unit['unit_id']}"
    ).status_code == 200

    response = client.patch(
        f"{BASE_URL}/{unit['unit_id']}/status",
        json={"unit_status": "retired"},
    )

    assert response.status_code == 200


@pytest.mark.security
def test_fake_identity_headers_rejected(client):

    set_identity(None)

    response = client.get(
        BASE_URL,
        headers={
            "X-User-Id": "fake-owner",
            "X-Role": "Owner",
        },
    )

    assert response.status_code == 401
