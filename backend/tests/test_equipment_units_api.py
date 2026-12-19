from datetime import datetime, timedelta
from uuid import uuid4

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
from sqlalchemy import func, select

from app.models import (
    EquipmentUnit,
    Inspection,
    User,
)

from app.auth.provider import UnavailableAuthProvider
from app.main import app
from app.models import Equipment

from accounts import account_id, seed_accounts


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
        user_id=account_id(1, role),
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
    seed_accounts(engine, "test_user")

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
        "maintenance_cycle",
        "maintenance_started_at",
    }

    assert data["equipment_id"] == 1
    assert data["asset_tag"] == "CAM-001"
    assert data["unit_status"] == "available"
    assert data["maintenance_started_at"] is None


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
    data = response.json()
    assert data["unit_status"] == "maintenance"
    assert data["maintenance_cycle"] == 1
    started = datetime.fromisoformat(data["maintenance_started_at"])
    assert started.utcoffset() == timedelta(0)
    assert client.get(f"{BASE_URL}/{unit['unit_id']}").json() == data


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
            ["view_products_inventory"],
        )
    )

    response = client.get(BASE_URL)

    assert response.status_code == 200


@pytest.mark.security
def test_view_permission_cannot_create(client):

    set_identity(
        make_identity(
            UserRole.ADMIN,
            ["view_products_inventory"],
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
            ["manage_equipment"],
        )
    )

    create_unit(client)


@pytest.mark.security
def test_create_permission_cannot_update_status(client):

    unit = create_unit(client)

    set_identity(
        make_identity(
            UserRole.ADMIN,
            ["manage_equipment"],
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
            ["update_equipment"],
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

# 建立器材檢查紀錄 API 測試

def inspection_url(unit_id):

    return f"{BASE_URL}/{unit_id}/inspections"


def inspection_payload(**changes):

    data = {
        "inspection_result": "passed",
        "damage_level": 0,
        "notes": "器材功能正常",
        "usage_days_since_service": 2,
    }

    data.update(changes)

    return data


def make_inspection_admin():

    return make_identity(
        UserRole.ADMIN,
        ["update_equipment"],
    )


def prepare_inspection_unit(client):

    set_identity(
        make_identity(UserRole.OWNER)
    )

    unit = create_unit(client)

    unit_id = unit["unit_id"]

    response = client.patch(
        f"{BASE_URL}/{unit_id}/status",
        json={
            "unit_status": "maintenance",
        },
    )

    assert response.status_code == 200

    return unit_id


def inspection_record_count():

    dependency = app.dependency_overrides[get_db]

    generator = dependency()

    db = next(generator)

    try:

        return db.scalar(
            select(
                func.count(Inspection.inspection_id)
            )
        )

    finally:

        generator.close()


def assert_inspection_error(
    response,
    status_code,
    error_code,
):

    assert response.status_code == status_code

    data = response.json()

    assert set(data) == {
        "error_code",
        "message",
        "details",
    }

    assert data["error_code"] == error_code


# 1. 管理員成功建立檢查紀錄

@pytest.mark.contract
def test_create_inspection_api_success(client):

    unit_id = prepare_inspection_unit(client)

    set_identity(
        make_inspection_admin()
    )

    response = client.post(
        inspection_url(unit_id),
        json=inspection_payload(),
    )

    assert response.status_code == 201

    data = response.json()

    assert data["unit_id"] == unit_id

    assert data["inspection_result"] == "passed"

    assert data["damage_level"] == 0

    assert data["maintenance_cycle"] == 1

    assert data["rental_id"] is None

    assert data["usage_days_since_service"] == 2

    assert set(data) == {
        "inspection_id",
        "unit_id",
        "rental_id",
        "inspector_id",
        "inspected_at",
        "inspection_result",
        "damage_level",
        "notes",
        "usage_days_since_service",
        "maintenance_cycle",
    }

    assert inspection_record_count() == 1

    dependency = app.dependency_overrides[get_db]

    generator = dependency()

    db = next(generator)

    try:

        inspection = db.get(
            Inspection,
            data["inspection_id"],
        )

        inspector = db.get(
            User,
            inspection.inspector_id,
        )

        unit = db.get(
            EquipmentUnit,
            unit_id,
        )

        assert inspector.id == account_id(1, UserRole.ADMIN)
        assert inspector.username == "test_user"

        assert inspection.maintenance_cycle == 1

        assert (
            inspection.inspected_at
            >= unit.maintenance_started_at
        )

        # 通過檢查不代表自動恢復出租

        assert unit.unit_status == "maintenance"

    finally:

        generator.close()


# 2. Owner 可以建立檢查紀錄

@pytest.mark.security
def test_create_inspection_api_owner(client):

    unit_id = prepare_inspection_unit(client)

    response = client.post(
        inspection_url(unit_id),
        json=inspection_payload(),
    )

    assert response.status_code == 201


# 3. 合法檢查結果及損壞程度

@pytest.mark.parametrize(
    "result,damage",
    [
        ("passed", 0),
        ("passed", 1),
        ("failed", 0),
        ("failed", 1),
        ("failed", 2),
        ("failed", 3),
    ],
)
def test_create_inspection_api_valid_result(
    client,
    result,
    damage,
):

    unit_id = prepare_inspection_unit(client)

    response = client.post(
        inspection_url(unit_id),
        json=inspection_payload(
            inspection_result=result,
            damage_level=damage,
        ),
    )

    assert response.status_code == 201

    assert response.json()["inspection_result"] == result

    assert response.json()["damage_level"] == damage

    detail = client.get(
        f"{BASE_URL}/{unit_id}"
    )

    assert detail.status_code == 200

    assert (
        detail.json()["unit_status"]
        == "maintenance"
    )


# 4. 選填欄位可以省略

@pytest.mark.contract
def test_create_inspection_api_optional_fields(client):

    unit_id = prepare_inspection_unit(client)

    response = client.post(
        inspection_url(unit_id),
        json={
            "inspection_result": "passed",
            "damage_level": 0,
        },
    )

    assert response.status_code == 201

    data = response.json()

    assert data["rental_id"] is None

    assert data["notes"] is None

    assert data["usage_days_since_service"] is None


# 5. 可以保留多次檢查歷史

def test_create_inspection_api_multiple_records(client):

    unit_id = prepare_inspection_unit(client)

    first = client.post(
        inspection_url(unit_id),
        json=inspection_payload(
            inspection_result="failed",
            damage_level=2,
        ),
    )

    second = client.post(
        inspection_url(unit_id),
        json=inspection_payload(),
    )

    assert first.status_code == 201

    assert second.status_code == 201

    assert (
        first.json()["inspection_id"]
        != second.json()["inspection_id"]
    )

    assert first.json()["maintenance_cycle"] == 1

    assert second.json()["maintenance_cycle"] == 1

    assert inspection_record_count() == 2


# 6. 未登入不得建立檢查

@pytest.mark.security
def test_create_inspection_api_requires_login(client):

    unit_id = prepare_inspection_unit(client)

    set_identity(None)

    response = client.post(
        inspection_url(unit_id),
        json=inspection_payload(),
    )

    assert_inspection_error(
        response,
        401,
        "authentication_required",
    )

    assert inspection_record_count() == 0


# 7. Customer 不得建立檢查

@pytest.mark.security
def test_create_inspection_api_customer_denied(client):

    unit_id = prepare_inspection_unit(client)

    set_identity(
        make_identity(
            UserRole.CUSTOMER,
            ["update_equipment"],
        )
    )

    response = client.post(
        inspection_url(unit_id),
        json=inspection_payload(),
    )

    assert_inspection_error(
        response,
        403,
        "permission_denied",
    )

    assert inspection_record_count() == 0


# 8. 其他管理員權限不能取代檢查權限

@pytest.mark.security
@pytest.mark.parametrize(
    "permission",
    [
        "view_products_inventory",
        "manage_equipment",
        "view_rentals",
        "checkout_rentals",
        "return_rentals",
        "edit_rentals",
    ],
)
def test_create_inspection_api_wrong_permission(
    client,
    permission,
):

    unit_id = prepare_inspection_unit(client)

    set_identity(
        make_identity(
            UserRole.ADMIN,
            [permission],
        )
    )

    response = client.post(
        inspection_url(unit_id),
        json=inspection_payload(),
    )

    assert_inspection_error(
        response,
        403,
        "permission_denied",
    )

    assert inspection_record_count() == 0


# 9. 停用帳號不得建立檢查

@pytest.mark.security
@pytest.mark.parametrize(
    "role",
    [
        UserRole.ADMIN,
        UserRole.OWNER,
    ],
)
def test_create_inspection_api_inactive_account(
    client,
    role,
):

    unit_id = prepare_inspection_unit(client)

    identity = make_identity(
        role,
        ["update_equipment"],
    )

    inactive_identity = identity.model_copy(
        update={
            "is_active": False,
        },
    )

    set_identity(inactive_identity)

    response = client.post(
        inspection_url(unit_id),
        json=inspection_payload(),
    )

    assert_inspection_error(
        response,
        403,
        "account_inactive",
    )

    assert inspection_record_count() == 0


# 10. 驗證服務不可用

@pytest.mark.security
def test_create_inspection_api_auth_unavailable(client):

    unit_id = prepare_inspection_unit(client)

    app.dependency_overrides[
        get_auth_provider
    ] = lambda: UnavailableAuthProvider()

    response = client.post(
        inspection_url(unit_id),
        json=inspection_payload(),
    )

    assert_inspection_error(
        response,
        503,
        "authentication_unavailable",
    )

    assert inspection_record_count() == 0


# 11. 不合法器材 ID

@pytest.mark.contract
@pytest.mark.parametrize(
    "unit_id",
    [
        0,
        -1,
        2**63,
        "invalid",
        "1.5",
    ],
)
def test_create_inspection_api_invalid_unit_id(
    client,
    unit_id,
):

    response = client.post(
        inspection_url(unit_id),
        json=inspection_payload(),
    )

    assert_inspection_error(
        response,
        422,
        "validation_error",
    )


# 12. 找不到器材

@pytest.mark.contract
def test_create_inspection_api_unit_not_found(client):

    response = client.post(
        inspection_url(999),
        json=inspection_payload(),
    )

    assert_inspection_error(
        response,
        404,
        "equipment_unit_not_found",
    )


# 13. 器材尚未進入維護狀態

def test_create_inspection_api_available_unit(client):

    unit = create_unit(client)

    response = client.post(
        inspection_url(unit["unit_id"]),
        json=inspection_payload(),
    )

    assert_inspection_error(
        response,
        409,
        "equipment_unit_not_in_maintenance",
    )

    assert inspection_record_count() == 0


# 14. 已退役器材不得執行檢查

def test_create_inspection_api_retired_unit(client):

    unit = create_unit(client)

    unit_id = unit["unit_id"]

    response = client.patch(
        f"{BASE_URL}/{unit_id}/status",
        json={
            "unit_status": "retired",
        },
    )

    assert response.status_code == 200

    response = client.post(
        inspection_url(unit_id),
        json=inspection_payload(),
    )

    assert_inspection_error(
        response,
        409,
        "equipment_unit_retired",
    )

    assert inspection_record_count() == 0


# 15. 找不到指定租借紀錄

def test_create_inspection_api_rental_not_found(client):

    unit_id = prepare_inspection_unit(client)

    response = client.post(
        inspection_url(unit_id),
        json=inspection_payload(
            rental_id=999,
        ),
    )

    assert_inspection_error(
        response,
        404,
        "rental_not_found",
    )

    assert inspection_record_count() == 0


# 16. 不合法 Request Body

@pytest.mark.contract
@pytest.mark.parametrize(
    "changes",
    [
        {"inspection_result": "unknown"},
        {"inspection_result": None},
        {"damage_level": -1},
        {"damage_level": 4},
        {"damage_level": True},
        {"damage_level": "1"},
        {"damage_level": 1.5},
        {"damage_level": 2},
        {"damage_level": 3},
        {"notes": "a" * 2001},
        {"usage_days_since_service": -1},
        {"usage_days_since_service": True},
        {"usage_days_since_service": "2"},
        {"usage_days_since_service": 2**63},
        {"rental_id": 0},
        {"rental_id": -1},
        {"rental_id": True},
        {"rental_id": "1"},
        {"rental_id": 2**63},
    ],
)
def test_create_inspection_api_invalid_body(
    client,
    changes,
):

    unit_id = prepare_inspection_unit(client)

    response = client.post(
        inspection_url(unit_id),
        json=inspection_payload(**changes),
    )

    assert_inspection_error(
        response,
        422,
        "validation_error",
    )

    assert inspection_record_count() == 0


# 17. 缺少必填欄位

@pytest.mark.contract
@pytest.mark.parametrize(
    "field",
    [
        "inspection_result",
        "damage_level",
    ],
)
def test_create_inspection_api_missing_field(
    client,
    field,
):

    unit_id = prepare_inspection_unit(client)

    data = inspection_payload()

    del data[field]

    response = client.post(
        inspection_url(unit_id),
        json=data,
    )

    assert_inspection_error(
        response,
        422,
        "validation_error",
    )


# 18. 禁止偽造後端控制欄位

@pytest.mark.security
@pytest.mark.parametrize(
    "changes",
    [
        {"inspector_id": 999},
        {"inspection_id": 999},
        {"unit_id": 999},
        {"maintenance_cycle": 999},
        {"inspected_at": "2030-01-01T00:00:00Z"},
        {"unit_status": "available"},
    ],
)
def test_create_inspection_api_forged_fields(
    client,
    changes,
):

    unit_id = prepare_inspection_unit(client)

    response = client.post(
        inspection_url(unit_id),
        json=inspection_payload(**changes),
    )

    assert_inspection_error(
        response,
        422,
        "validation_error",
    )

    assert inspection_record_count() == 0


# 19. 偽造登入 Header 不得建立檢查

@pytest.mark.security
def test_create_inspection_api_fake_headers(client):

    unit_id = prepare_inspection_unit(client)

    set_identity(None)

    response = client.post(
        inspection_url(unit_id),
        json=inspection_payload(),
        headers={
            "X-User-Id": "fake-owner",
            "X-Role": "Owner",
        },
    )

    assert_inspection_error(
        response,
        401,
        "authentication_required",
    )

    assert inspection_record_count() == 0


# 20. Swagger 必須包含檢查 API

@pytest.mark.contract
def test_create_inspection_api_openapi(client):

    response = client.get("/openapi.json")

    assert response.status_code == 200

    path = (
        "/api/v1/equipment-units/"
        "{unit_id}/inspections"
    )

    operation = response.json()["paths"][path]["post"]

    assert {
        "201",
        "401",
        "403",
        "404",
        "409",
        "422",
        "503",
    }.issubset(
        operation["responses"]
    )

    request_schema = (
        operation["requestBody"]
        ["content"]["application/json"]
        ["schema"]
    )

    assert request_schema["$ref"] == (
        "#/components/schemas/InspectionCreate"
    )

    response_schema = (
        operation["responses"]["201"]
        ["content"]["application/json"]
        ["schema"]
    )

    assert response_schema["$ref"] == (
        "#/components/schemas/InspectionRead"
    )

# 查詢器材檢查紀錄 API 測試

def make_inspection_read_admin():

    return make_identity(
        UserRole.ADMIN,
        ["view_products_inventory"],
    )


def prepare_inspection_records(
    client,
    quantity=3,
):

    unit_id = prepare_inspection_unit(client)

    records = []

    for index in range(quantity):

        response = client.post(
            inspection_url(unit_id),
            json=inspection_payload(
                notes=f"第 {index + 1} 次檢查",
            ),
        )

        assert response.status_code == 201

        records.append(response.json())

    return unit_id, records


# 1. 管理員成功查詢檢查紀錄

@pytest.mark.contract
def test_list_inspections_api_success(client):

    unit_id, records = prepare_inspection_records(
        client,
        quantity=3,
    )

    set_identity(
        make_inspection_read_admin()
    )

    response = client.get(
        inspection_url(unit_id)
    )

    assert response.status_code == 200

    data = response.json()

    assert isinstance(data, list)

    assert len(data) == 3

    assert data == list(reversed(records))

    assert all(
        record["unit_id"] == unit_id
        for record in data
    )

    assert inspection_record_count() == 3


# 2. Owner 可以查詢檢查紀錄

@pytest.mark.security
def test_list_inspections_api_owner(client):

    unit_id, records = prepare_inspection_records(
        client,
        quantity=1,
    )

    set_identity(
        make_identity(UserRole.OWNER)
    )

    response = client.get(
        inspection_url(unit_id)
    )

    assert response.status_code == 200

    assert response.json() == records


# 3. 尚無檢查紀錄時回傳空陣列

@pytest.mark.contract
def test_list_inspections_api_empty(client):

    unit_id = prepare_inspection_unit(client)

    response = client.get(
        inspection_url(unit_id)
    )

    assert response.status_code == 200

    assert response.json() == []


# 4. 最新檢查紀錄優先

def test_list_inspections_api_order(client):

    unit_id, records = prepare_inspection_records(
        client,
        quantity=5,
    )

    response = client.get(
        inspection_url(unit_id)
    )

    assert response.status_code == 200

    data = response.json()

    expected_ids = [
        record["inspection_id"]
        for record in reversed(records)
    ]

    actual_ids = [
        record["inspection_id"]
        for record in data
    ]

    assert actual_ids == expected_ids


# 5. 不得混入其他器材的檢查紀錄

def test_list_inspections_api_unit_isolation(client):

    first_unit_id, first_records = (
        prepare_inspection_records(
            client,
            quantity=2,
        )
    )

    set_identity(
        make_identity(UserRole.OWNER)
    )

    response = client.post(
        BASE_URL,
        json={
            "equipment_id": 1,
            "asset_tag": "INSPECTION-SECOND-UNIT",
        },
    )

    assert response.status_code == 201

    second_unit_id = response.json()["unit_id"]

    response = client.patch(
        f"{BASE_URL}/{second_unit_id}/status",
        json={
            "unit_status": "maintenance",
        },
    )

    assert response.status_code == 200

    response = client.post(
        inspection_url(second_unit_id),
        json=inspection_payload(),
    )

    assert response.status_code == 201

    second_record = response.json()

    first_response = client.get(
        inspection_url(first_unit_id)
    )

    second_response = client.get(
        inspection_url(second_unit_id)
    )

    assert first_response.status_code == 200

    assert second_response.status_code == 200

    assert first_response.json() == list(
        reversed(first_records)
    )

    assert second_response.json() == [
        second_record
    ]

    assert inspection_record_count() == 3


# 6. 分頁查詢

@pytest.mark.contract
@pytest.mark.parametrize(
    "limit,offset",
    [
        (1, 0),
        (2, 0),
        (2, 2),
        (3, 1),
        (5, 0),
        (100, 0),
        (1, 5),
        (1, 100),
    ],
)
def test_list_inspections_api_pagination(
    client,
    limit,
    offset,
):

    unit_id, records = prepare_inspection_records(
        client,
        quantity=5,
    )

    response = client.get(
        inspection_url(unit_id),
        params={
            "limit": limit,
            "offset": offset,
        },
    )

    assert response.status_code == 200

    expected = list(reversed(records))

    assert response.json() == expected[
        offset:offset + limit
    ]


# 7. 預設最多回傳 50 筆

def test_list_inspections_api_default_limit(client):

    unit_id, records = prepare_inspection_records(
        client,
        quantity=51,
    )

    response = client.get(
        inspection_url(unit_id)
    )

    assert response.status_code == 200

    assert len(response.json()) == 50

    assert response.json() == list(
        reversed(records)
    )[:50]

    assert inspection_record_count() == 51


# 8. 保留不同檢查結果

def test_list_inspections_api_failed_and_passed(client):

    unit_id = prepare_inspection_unit(client)

    failed = client.post(
        inspection_url(unit_id),
        json=inspection_payload(
            inspection_result="failed",
            damage_level=2,
            notes="需要維修",
        ),
    )

    passed = client.post(
        inspection_url(unit_id),
        json=inspection_payload(
            inspection_result="passed",
            damage_level=0,
            notes="維修完成",
        ),
    )

    assert failed.status_code == 201

    assert passed.status_code == 201

    response = client.get(
        inspection_url(unit_id)
    )

    assert response.status_code == 200

    assert response.json() == [
        passed.json(),
        failed.json(),
    ]


# 9. 保留不同維護週期的歷史紀錄

def test_list_inspections_api_multiple_cycles(client):

    unit_id, records = prepare_inspection_records(
        client,
        quantity=1,
    )

    # 直接準備第二個維護週期的測試資料。
    # 正式操作仍須透過 Maintenance Service。

    dependency = app.dependency_overrides[get_db]

    generator = dependency()

    db = next(generator)

    try:

        unit = db.get(
            EquipmentUnit,
            unit_id,
        )

        unit.maintenance_cycle = 2

        db.commit()

    finally:

        generator.close()

    response = client.post(
        inspection_url(unit_id),
        json=inspection_payload(
            notes="第二個維護週期",
        ),
    )

    assert response.status_code == 201

    second_record = response.json()

    assert second_record["maintenance_cycle"] == 2

    response = client.get(
        inspection_url(unit_id)
    )

    assert response.status_code == 200

    data = response.json()

    assert data == [
        second_record,
        records[0],
    ]

    assert [
        record["maintenance_cycle"]
        for record in data
    ] == [2, 1]


# 10. 器材恢復出租或退役後仍可查詢歷史

@pytest.mark.parametrize(
    "unit_status",
    [
        "available",
        "retired",
    ],
)
def test_list_inspections_api_historical_records(
    client,
    unit_status,
):

    unit_id, records = prepare_inspection_records(
        client,
        quantity=2,
    )

    # 模擬已完成狀態轉換的測試資料

    dependency = app.dependency_overrides[get_db]

    generator = dependency()

    db = next(generator)

    try:

        unit = db.get(
            EquipmentUnit,
            unit_id,
        )

        unit.unit_status = unit_status

        unit.maintenance_started_at = None

        db.commit()

    finally:

        generator.close()

    response = client.get(
        inspection_url(unit_id)
    )

    assert response.status_code == 200

    assert response.json() == list(
        reversed(records)
    )


# 11. 查詢不得新增或修改檢查紀錄

def test_list_inspections_api_read_only(client):

    unit_id, records = prepare_inspection_records(
        client,
        quantity=2,
    )

    first = client.get(
        inspection_url(unit_id)
    )

    second = client.get(
        inspection_url(unit_id)
    )

    assert first.status_code == 200

    assert second.status_code == 200

    assert first.json() == second.json()

    assert first.json() == list(
        reversed(records)
    )

    assert inspection_record_count() == 2

    detail = client.get(
        f"{BASE_URL}/{unit_id}"
    )

    assert detail.status_code == 200

    assert (
        detail.json()["unit_status"]
        == "maintenance"
    )


# 12. 未登入不得查詢

@pytest.mark.security
def test_list_inspections_api_requires_login(client):

    unit_id, _ = prepare_inspection_records(
        client,
        quantity=1,
    )

    set_identity(None)

    response = client.get(
        inspection_url(unit_id)
    )

    assert_inspection_error(
        response,
        401,
        "authentication_required",
    )


# 13. Customer 不得查詢

@pytest.mark.security
def test_list_inspections_api_customer_denied(client):

    unit_id, _ = prepare_inspection_records(
        client,
        quantity=1,
    )

    set_identity(
        make_identity(
            UserRole.CUSTOMER,
            ["view_products_inventory"],
        )
    )

    response = client.get(
        inspection_url(unit_id)
    )

    assert_inspection_error(
        response,
        403,
        "permission_denied",
    )


# 14. 其他權限不能取代查詢權限

@pytest.mark.security
@pytest.mark.parametrize(
    "permission",
    [
        "update_equipment",
        "manage_equipment",
        "view_rentals",
        "checkout_rentals",
        "return_rentals",
        "edit_rentals",
    ],
)
def test_list_inspections_api_wrong_permission(
    client,
    permission,
):

    unit_id, _ = prepare_inspection_records(
        client,
        quantity=1,
    )

    set_identity(
        make_identity(
            UserRole.ADMIN,
            [permission],
        )
    )

    response = client.get(
        inspection_url(unit_id)
    )

    assert_inspection_error(
        response,
        403,
        "permission_denied",
    )


# 15. 停用帳號不得查詢

@pytest.mark.security
@pytest.mark.parametrize(
    "role",
    [
        UserRole.ADMIN,
        UserRole.OWNER,
    ],
)
def test_list_inspections_api_inactive_account(
    client,
    role,
):

    unit_id = prepare_inspection_unit(client)

    identity = make_identity(
        role,
        ["view_products_inventory"],
    )

    set_identity(
        identity.model_copy(
            update={
                "is_active": False,
            },
        )
    )

    response = client.get(
        inspection_url(unit_id)
    )

    assert_inspection_error(
        response,
        403,
        "account_inactive",
    )


# 16. 身分驗證服務不可用

@pytest.mark.security
def test_list_inspections_api_auth_unavailable(client):

    unit_id = prepare_inspection_unit(client)

    app.dependency_overrides[
        get_auth_provider
    ] = lambda: UnavailableAuthProvider()

    response = client.get(
        inspection_url(unit_id)
    )

    assert_inspection_error(
        response,
        503,
        "authentication_unavailable",
    )


# 17. 偽造登入 Header 不得查詢

@pytest.mark.security
def test_list_inspections_api_fake_headers(client):

    unit_id = prepare_inspection_unit(client)

    set_identity(None)

    response = client.get(
        inspection_url(unit_id),
        headers={
            "X-User-Id": "fake-owner",
            "X-Role": "Owner",
        },
    )

    assert_inspection_error(
        response,
        401,
        "authentication_required",
    )


# 18. 不合法器材 ID

@pytest.mark.contract
@pytest.mark.parametrize(
    "unit_id",
    [
        0,
        -1,
        2**63,
        "invalid",
        "1.5",
    ],
)
def test_list_inspections_api_invalid_unit_id(
    client,
    unit_id,
):

    response = client.get(
        inspection_url(unit_id)
    )

    assert_inspection_error(
        response,
        422,
        "validation_error",
    )


# 19. 找不到指定器材

@pytest.mark.contract
def test_list_inspections_api_unit_not_found(client):

    response = client.get(
        inspection_url(999)
    )

    assert_inspection_error(
        response,
        404,
        "equipment_unit_not_found",
    )


# 20. 不合法分頁參數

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
def test_list_inspections_api_invalid_pagination(
    client,
    params,
):

    unit_id = prepare_inspection_unit(client)

    response = client.get(
        inspection_url(unit_id),
        params=params,
    )

    assert_inspection_error(
        response,
        422,
        "validation_error",
    )


# 21. Swagger 必須包含 GET 與 POST

@pytest.mark.contract
def test_list_inspections_api_openapi(client):

    response = client.get("/openapi.json")

    assert response.status_code == 200

    path = (
        "/api/v1/equipment-units/"
        "{unit_id}/inspections"
    )

    operations = response.json()["paths"][path]

    assert "get" in operations

    assert "post" in operations

    operation = operations["get"]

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
        "#/components/schemas/InspectionRead"
    )

    parameters = {
        parameter["name"]: parameter
        for parameter in operation["parameters"]
    }

    assert parameters["limit"]["schema"]["default"] == 50

    assert parameters["limit"]["schema"]["minimum"] == 1

    assert parameters["limit"]["schema"]["maximum"] == 100

    assert parameters["offset"]["schema"]["default"] == 0

    assert parameters["offset"]["schema"]["minimum"] == 0

# 安全恢復出租 API 測試

def release_url(unit_id):

    return f"{BASE_URL}/{unit_id}/release"


def make_release_admin():

    return make_identity(
        UserRole.ADMIN,
        ["update_equipment"],
    )


def prepare_release_unit(client):

    unit_id = prepare_inspection_unit(client)

    response = client.post(
        inspection_url(unit_id),
        json=inspection_payload(),
    )

    assert response.status_code == 201

    return unit_id


def get_release_unit_state(unit_id):

    dependency = app.dependency_overrides[get_db]

    generator = dependency()

    db = next(generator)

    try:

        unit = db.get(
            EquipmentUnit,
            unit_id,
        )

        return {
            "unit_status": unit.unit_status,
            "maintenance_cycle": unit.maintenance_cycle,
            "maintenance_started_at": (
                unit.maintenance_started_at
            ),
        }

    finally:

        generator.close()


# 1. 管理員成功恢復出租

@pytest.mark.contract
def test_release_api_success(client):

    unit_id = prepare_release_unit(client)

    set_identity(
        make_release_admin()
    )

    response = client.post(
        release_url(unit_id)
    )

    assert response.status_code == 200

    data = response.json()

    assert data["unit_id"] == unit_id

    assert data["unit_status"] == "available"
    assert data["maintenance_started_at"] is None

    assert set(data) == {
        "unit_id",
        "equipment_id",
        "asset_tag",
        "unit_status",
        "maintenance_cycle",
        "maintenance_started_at",
    }

    state = get_release_unit_state(unit_id)

    assert state["unit_status"] == "available"

    assert state["maintenance_cycle"] == 1

    assert state["maintenance_started_at"] is None

    assert inspection_record_count() == 1


# 2. Owner 可以恢復出租

@pytest.mark.security
def test_release_api_owner(client):

    unit_id = prepare_release_unit(client)

    set_identity(
        make_identity(UserRole.OWNER)
    )

    response = client.post(
        release_url(unit_id)
    )

    assert response.status_code == 200

    assert (
        response.json()["unit_status"]
        == "available"
    )


# 3. 合法損壞程度可以恢復出租

@pytest.mark.parametrize(
    "damage_level",
    [0, 1],
)
def test_release_api_valid_damage(
    client,
    damage_level,
):

    unit_id = prepare_inspection_unit(client)

    inspection = client.post(
        inspection_url(unit_id),
        json=inspection_payload(
            damage_level=damage_level,
        ),
    )

    assert inspection.status_code == 201

    response = client.post(
        release_url(unit_id)
    )

    assert response.status_code == 200

    assert (
        response.json()["unit_status"]
        == "available"
    )


# 4. 未登入不得恢復出租

@pytest.mark.security
def test_release_api_requires_login(client):

    unit_id = prepare_release_unit(client)

    before = get_release_unit_state(unit_id)

    set_identity(None)

    response = client.post(
        release_url(unit_id)
    )

    assert_inspection_error(
        response,
        401,
        "authentication_required",
    )

    assert get_release_unit_state(unit_id) == before


# 5. Customer 不得恢復出租

@pytest.mark.security
def test_release_api_customer_denied(client):

    unit_id = prepare_release_unit(client)

    before = get_release_unit_state(unit_id)

    set_identity(
        make_identity(
            UserRole.CUSTOMER,
            ["update_equipment"],
        )
    )

    response = client.post(
        release_url(unit_id)
    )

    assert_inspection_error(
        response,
        403,
        "permission_denied",
    )

    assert get_release_unit_state(unit_id) == before


# 6. 其他權限不能取代恢復出租權限

@pytest.mark.security
@pytest.mark.parametrize(
    "permission",
    [
        "view_products_inventory",
        "manage_equipment",
        "view_rentals",
        "checkout_rentals",
        "return_rentals",
        "edit_rentals",
    ],
)
def test_release_api_wrong_permission(
    client,
    permission,
):

    unit_id = prepare_release_unit(client)

    before = get_release_unit_state(unit_id)

    set_identity(
        make_identity(
            UserRole.ADMIN,
            [permission],
        )
    )

    response = client.post(
        release_url(unit_id)
    )

    assert_inspection_error(
        response,
        403,
        "permission_denied",
    )

    assert get_release_unit_state(unit_id) == before


# 7. 停用帳號不得恢復出租

@pytest.mark.security
@pytest.mark.parametrize(
    "role",
    [
        UserRole.ADMIN,
        UserRole.OWNER,
    ],
)
def test_release_api_inactive_account(
    client,
    role,
):

    unit_id = prepare_release_unit(client)

    identity = make_identity(
        role,
        ["update_equipment"],
    )

    set_identity(
        identity.model_copy(
            update={
                "is_active": False,
            },
        )
    )

    response = client.post(
        release_url(unit_id)
    )

    assert_inspection_error(
        response,
        403,
        "account_inactive",
    )

    assert (
        get_release_unit_state(unit_id)["unit_status"]
        == "maintenance"
    )


# 8. 身分驗證服務不可用

@pytest.mark.security
def test_release_api_auth_unavailable(client):

    unit_id = prepare_release_unit(client)

    app.dependency_overrides[
        get_auth_provider
    ] = lambda: UnavailableAuthProvider()

    response = client.post(
        release_url(unit_id)
    )

    assert_inspection_error(
        response,
        503,
        "authentication_unavailable",
    )

    assert (
        get_release_unit_state(unit_id)["unit_status"]
        == "maintenance"
    )


# 9. 偽造登入 Header 不得恢復出租

@pytest.mark.security
def test_release_api_fake_headers(client):

    unit_id = prepare_release_unit(client)

    set_identity(None)

    response = client.post(
        release_url(unit_id),
        headers={
            "X-User-Id": "fake-owner",
            "X-Role": "Owner",
        },
    )

    assert_inspection_error(
        response,
        401,
        "authentication_required",
    )

    assert (
        get_release_unit_state(unit_id)["unit_status"]
        == "maintenance"
    )


# 10. 不合法器材 ID

@pytest.mark.contract
@pytest.mark.parametrize(
    "unit_id",
    [
        0,
        -1,
        2**63,
        "invalid",
        "1.5",
    ],
)
def test_release_api_invalid_unit_id(
    client,
    unit_id,
):

    set_identity(
        make_identity(UserRole.OWNER)
    )

    response = client.post(
        release_url(unit_id)
    )

    assert_inspection_error(
        response,
        422,
        "validation_error",
    )


# 11. 找不到指定器材

@pytest.mark.contract
def test_release_api_unit_not_found(client):

    set_identity(
        make_identity(UserRole.OWNER)
    )

    response = client.post(
        release_url(999)
    )

    assert_inspection_error(
        response,
        404,
        "equipment_unit_not_found",
    )


# 12. 尚未執行檢查不得恢復出租

def test_release_api_inspection_required(client):

    unit_id = prepare_inspection_unit(client)

    before = get_release_unit_state(unit_id)

    response = client.post(
        release_url(unit_id)
    )

    assert_inspection_error(
        response,
        409,
        "inspection_required",
    )

    assert get_release_unit_state(unit_id) == before

    assert inspection_record_count() == 0


# 13. 最新檢查未通過不得恢復出租

@pytest.mark.parametrize(
    "damage_level",
    [0, 1, 2, 3],
)
def test_release_api_failed_inspection(
    client,
    damage_level,
):

    unit_id = prepare_inspection_unit(client)

    inspection = client.post(
        inspection_url(unit_id),
        json=inspection_payload(
            inspection_result="failed",
            damage_level=damage_level,
        ),
    )

    assert inspection.status_code == 201

    before = get_release_unit_state(unit_id)

    response = client.post(
        release_url(unit_id)
    )

    assert_inspection_error(
        response,
        409,
        "inspection_not_passed",
    )

    assert get_release_unit_state(unit_id) == before

    assert inspection_record_count() == 1


# 14. 不得使用較早的合格紀錄

def test_release_api_latest_failed(client):

    unit_id = prepare_release_unit(client)

    failed = client.post(
        inspection_url(unit_id),
        json=inspection_payload(
            inspection_result="failed",
            damage_level=2,
        ),
    )

    assert failed.status_code == 201

    response = client.post(
        release_url(unit_id)
    )

    assert_inspection_error(
        response,
        409,
        "inspection_not_passed",
    )

    assert (
        get_release_unit_state(unit_id)["unit_status"]
        == "maintenance"
    )

    assert inspection_record_count() == 2


# 15. 維修後重新檢查合格可以恢復出租

def test_release_api_latest_passed(client):

    unit_id = prepare_inspection_unit(client)

    failed = client.post(
        inspection_url(unit_id),
        json=inspection_payload(
            inspection_result="failed",
            damage_level=3,
        ),
    )

    assert failed.status_code == 201

    passed = client.post(
        inspection_url(unit_id),
        json=inspection_payload(),
    )

    assert passed.status_code == 201

    response = client.post(
        release_url(unit_id)
    )

    assert response.status_code == 200

    assert (
        response.json()["unit_status"]
        == "available"
    )

    assert inspection_record_count() == 2


# 16. 已退役器材不得恢復出租

def test_release_api_retired_unit(client):

    unit_id = prepare_release_unit(client)

    retired = client.patch(
        f"{BASE_URL}/{unit_id}/status",
        json={
            "unit_status": "retired",
        },
    )

    assert retired.status_code == 200

    before = get_release_unit_state(unit_id)

    response = client.post(
        release_url(unit_id)
    )

    assert_inspection_error(
        response,
        409,
        "equipment_unit_retired",
    )

    assert get_release_unit_state(unit_id) == before


# 17. 已可出租器材不需要再次恢復

def test_release_api_available_unit(client):

    set_identity(
        make_identity(UserRole.OWNER)
    )

    unit = create_unit(client)

    unit_id = unit["unit_id"]

    before = get_release_unit_state(unit_id)

    response = client.post(
        release_url(unit_id)
    )

    assert response.status_code == 409

    assert get_release_unit_state(unit_id) == before


# 18. 重複恢復出租不得修改歷史

def test_release_api_repeated_request(client):

    unit_id = prepare_release_unit(client)

    first = client.post(
        release_url(unit_id)
    )

    assert first.status_code == 200

    before = get_release_unit_state(unit_id)

    second = client.post(
        release_url(unit_id)
    )

    assert second.status_code == 409

    assert get_release_unit_state(unit_id) == before

    assert inspection_record_count() == 1


# 19. 禁止直接修改狀態繞過安全檢查

def test_release_api_direct_status_blocked(client):

    unit_id = prepare_release_unit(client)

    before = get_release_unit_state(unit_id)

    response = client.patch(
        f"{BASE_URL}/{unit_id}/status",
        json={
            "unit_status": "available",
        },
    )

    assert_inspection_error(
        response,
        409,
        "inspection_required",
    )

    assert get_release_unit_state(unit_id) == before

    # 必須透過專用 Release API

    response = client.post(
        release_url(unit_id)
    )

    assert response.status_code == 200


# 20. 上一維護週期的檢查不能重複使用

def test_release_api_old_cycle_rejected(client):

    unit_id = prepare_release_unit(client)

    first = client.post(
        release_url(unit_id)
    )

    assert first.status_code == 200

    # 重新進入維護狀態

    maintenance = client.patch(
        f"{BASE_URL}/{unit_id}/status",
        json={
            "unit_status": "maintenance",
        },
    )

    assert maintenance.status_code == 200

    before = get_release_unit_state(unit_id)

    assert before["maintenance_cycle"] == 2

    response = client.post(
        release_url(unit_id)
    )

    assert_inspection_error(
        response,
        409,
        "inspection_cycle_mismatch",
    )

    assert get_release_unit_state(unit_id) == before

    assert inspection_record_count() == 1


# 21. 完成兩次完整維護週期

def test_release_api_two_complete_cycles(client):

    unit_id = prepare_inspection_unit(client)

    records = []

    for cycle in [1, 2]:

        if cycle == 2:

            maintenance = client.patch(
                f"{BASE_URL}/{unit_id}/status",
                json={
                    "unit_status": "maintenance",
                },
            )

            assert maintenance.status_code == 200

        inspection = client.post(
            inspection_url(unit_id),
            json=inspection_payload(
                notes=f"維護週期 {cycle} 檢查",
            ),
        )

        assert inspection.status_code == 201

        assert (
            inspection.json()["maintenance_cycle"]
            == cycle
        )

        records.append(inspection.json())

        release = client.post(
            release_url(unit_id)
        )

        assert release.status_code == 200

        state = get_release_unit_state(unit_id)

        assert state["unit_status"] == "available"

        assert state["maintenance_cycle"] == cycle

        assert state["maintenance_started_at"] is None

    history = client.get(
        inspection_url(unit_id)
    )

    assert history.status_code == 200

    assert history.json() == list(
        reversed(records)
    )

    assert inspection_record_count() == 2


# 22. 恢復出租不影響其他器材

def test_release_api_unit_isolation(client):

    first_unit_id = prepare_release_unit(client)

    second = client.post(
        BASE_URL,
        json={
            "equipment_id": 1,
            "asset_tag": "RELEASE-SECOND-UNIT",
        },
    )

    assert second.status_code == 201

    second_unit_id = second.json()["unit_id"]

    maintenance = client.patch(
        f"{BASE_URL}/{second_unit_id}/status",
        json={
            "unit_status": "maintenance",
        },
    )

    assert maintenance.status_code == 200

    before = get_release_unit_state(second_unit_id)

    response = client.post(
        release_url(first_unit_id)
    )

    assert response.status_code == 200

    assert (
        get_release_unit_state(first_unit_id)["unit_status"]
        == "available"
    )

    assert (
        get_release_unit_state(second_unit_id)
        == before
    )


# 23. Swagger 必須包含恢復出租 API

@pytest.mark.contract
def test_release_api_openapi(client):

    response = client.get("/openapi.json")

    assert response.status_code == 200

    path = (
        "/api/v1/equipment-units/"
        "{unit_id}/release"
    )

    operation = response.json()["paths"][path]["post"]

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
        "#/components/schemas/EquipmentUnitRead"
    )


@pytest.mark.contract
def test_inspection_idempotency_header_replay(client):
    unit_id = prepare_inspection_unit(client)
    set_identity(make_inspection_admin())
    url = inspection_url(unit_id)
    headers = {"Idempotency-Key": str(uuid4()), "X-Inspection-Cycle": "1"}
    first = client.post(url, json=inspection_payload(), headers=headers)
    assert first.status_code == 201
    replay = client.post(url, json=inspection_payload(), headers=headers)
    assert replay.status_code == 201
    assert replay.json() == first.json()
    assert "request_key" not in replay.json()
    conflict = client.post(url, json={**inspection_payload(), "notes": "changed"}, headers=headers)
    assert conflict.status_code == 409
    assert conflict.json()["error_code"] == "idempotency_conflict"
    assert inspection_record_count() == 1
    set_identity(make_identity(UserRole.CUSTOMER))
    assert client.post(url, json=inspection_payload(), headers=headers).status_code == 403


DUPLICATE_HEADER_KEY = str(uuid4())


@pytest.mark.parametrize("headers,code", [
    ([("Idempotency-Key", "")], "invalid_idempotency_key"),
    ([("Idempotency-Key", "not-a-uuid")], "invalid_idempotency_key"),
    ([("Idempotency-Key", DUPLICATE_HEADER_KEY),
      ("Idempotency-Key", DUPLICATE_HEADER_KEY)], "invalid_idempotency_key"),
    ([("X-Inspection-Cycle", "1")], "invalid_inspection_cycle"),
    ([("Idempotency-Key", DUPLICATE_HEADER_KEY),
      ("X-Inspection-Cycle", "0")], "invalid_inspection_cycle"),
])
def test_invalid_inspection_headers_do_not_write(client, headers, code):
    unit_id = prepare_inspection_unit(client)
    set_identity(make_inspection_admin())
    response = client.post(inspection_url(unit_id), json=inspection_payload(), headers=headers)
    assert response.status_code == 422
    assert response.json()["error_code"] == code
    assert inspection_record_count() == 0


@pytest.mark.security
def test_stale_browser_actor_cannot_create_inspection_under_new_account(client):
    unit_id = prepare_inspection_unit(client)
    set_identity(make_inspection_admin())
    response = client.post(inspection_url(unit_id), json=inspection_payload(), headers={
        "Idempotency-Key": str(uuid4()),
        "X-Inspection-Cycle": "1",
        "X-Inspection-Actor": "%5B%22local%22%2C%22different-user%22%5D",
    })
    assert response.status_code == 409
    assert response.json()["error_code"] == "inspection_actor_mismatch"
    assert inspection_record_count() == 0
