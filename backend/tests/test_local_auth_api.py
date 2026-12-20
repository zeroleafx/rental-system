import time
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.auth import local
from app.database import Base, get_db, make_engine
from app.main import app
from app.models import AuthSession, Booking, Role, User
from sqlalchemy.orm import Session

AUTH = "/api/v1/auth"
ORIGIN = "http://localhost:5173"
HEADERS = {"X-Auth-Request": "1", "Origin": ORIGIN}
CREDENTIALS = {"username": "customer_a", "email": "customer_a@example.com", "password": "example-test-123"}


@pytest.fixture
def setup(tmp_path, monkeypatch):
    engine = make_engine(f"sqlite:///{tmp_path / 'auth.db'}")
    Base.metadata.create_all(engine)

    def test_db():
        with Session(engine) as session:
            yield session
    monkeypatch.setenv("RENTAL_BROWSER_ORIGIN", ORIGIN)
    monkeypatch.setitem(app.dependency_overrides, get_db, test_db)
    with TestClient(app) as client:
        yield client, engine
    engine.dispose()


def post(client, path, data=None, headers=HEADERS):
    return client.post(AUTH + path, json=data, headers=headers)


@pytest.mark.security
def test_upstream_login_cycle_and_existing_frontend_summary(setup):
    client, engine = setup
    assert client.get(AUTH + "/me").status_code == 401
    response = post(client, "/register", {**CREDENTIALS, "role": "admin", "permissions": ["view_rentals"]})
    assert response.status_code == 201
    assert response.json() == {"user_id": 1, "username": "customer_a", "email": "customer_a@example.com", "role": "customer"}
    assert response.headers["cache-control"] == "no-store"
    assert post(client, "/register", CREDENTIALS).status_code == 409
    assert post(client, "/login", {**CREDENTIALS, "password": "wrong-password"}).status_code == 401
    response = post(client, "/login", CREDENTIALS)
    assert response.status_code == 200
    assert "HttpOnly" in response.headers["set-cookie"]
    assert "SameSite=strict" in response.headers["set-cookie"]
    first = client.cookies[local.COOKIE_NAME]
    assert client.get(AUTH + "/me").json() == {"username": "customer_a", "email": "customer_a@example.com", "role": "Customer", "permissions": []}
    with Session(engine) as db:
        assert db.scalar(select(User.password_hash)).startswith("scrypt$")
        assert db.scalar(select(AuthSession.token_hash)) == local.token_digest(first)
    assert post(client, "/login", CREDENTIALS).status_code == 200
    second = client.cookies[local.COOKIE_NAME]
    assert second != first
    with Session(engine) as db:
        assert list(db.scalars(select(AuthSession.token_hash))) == [local.token_digest(second)]
    assert post(client, "/logout").status_code == 204
    for token in (first, second):
        client.cookies.set(local.COOKIE_NAME, token)
        assert client.get(AUTH + "/me").status_code == 401
    assert post(client, "/logout").status_code == 204


@pytest.mark.security
@pytest.mark.parametrize("headers", [{}, {"X-Auth-Request": "1", "Origin": "https://wrong.example"},
                                    {"X-Auth-Request": "0", "Origin": ORIGIN}])
def test_write_origin_required(setup, headers):
    client, _ = setup
    for path in ("/register", "/login", "/logout"):
        result = post(client, path, CREDENTIALS, headers)
        assert result.status_code == 403
        assert result.headers["cache-control"] == "no-store"


@pytest.mark.security
def test_validation_errors_never_echo_credentials(setup):
    client, _ = setup
    password = "synthetic-invalid-value" * 20
    result = post(client, "/login", {"email": "a@example.com", "password": password})
    assert result.status_code == 422
    assert password not in result.text
    assert result.json()["error_code"] == "validation_error"
    assert result.headers["cache-control"] == "no-store"



@pytest.mark.security
def test_expiry_disable_and_role_changes_are_rechecked(setup):
    client, engine = setup
    with Session(engine) as db:
        role = Role(name="admin")
        db.add(role)
        db.flush()
        db.add(User(id=42, username="local_admin", role_id=role.id, password_hash="unused-in-this-test"))
        db.flush()
        token = "a" * 43
        db.add(AuthSession(token_hash=local.token_digest(token), user_id=42, expires_at=int(time.time()) + 300))
        db.commit()
    client.cookies.set(local.COOKIE_NAME, token)
    assert client.get(AUTH + "/me").json() == {"username": "local_admin", "email": None, "role": "Admin", "permissions": []}
    # Local identity is valid but no admin permissions are implied.
    assert client.get("/api/v1/admin/bookings").status_code == 403
    assert client.get("/api/v1/bookings/me").json() == []
    with Session(engine) as db:
        db.get(Role, db.get(User, 42).role_id).name = "unrecognized"
        db.commit()
    assert client.get(AUTH + "/me").json()["error_code"] == "permission_denied"
    with Session(engine) as db:
        db.get(Role, db.get(User, 42).role_id).name = "admin"
        db.get(User, 42).is_active = False
        db.commit()
    assert client.get(AUTH + "/me").json()["error_code"] == "account_inactive"
    with Session(engine) as db:
        db.get(User, 42).is_active = True
        db.get(AuthSession, local.token_digest(token)).expires_at = int(time.time()) - 1
        db.commit()
    assert client.get(AUTH + "/me").status_code == 401


@pytest.mark.security
def test_invalid_origin_and_cookie_secure(setup, monkeypatch):
    client, _ = setup
    monkeypatch.setenv("RENTAL_BROWSER_ORIGIN", "http://external.example")
    assert post(client, "/register", CREDENTIALS).status_code == 503
    assert client.get(AUTH + "/me").status_code == 503
    monkeypatch.setenv("RENTAL_BROWSER_ORIGIN", "https://rental.example")
    headers = {"X-Auth-Request": "1", "Origin": "https://rental.example"}
    assert post(client, "/register", CREDENTIALS, headers).status_code == 201
    response = post(client, "/login", CREDENTIALS, headers)
    assert response.status_code == 200
    assert "Secure" in response.headers["set-cookie"]


def seed_local_session(db, user_id, role_name, token_char):
    role = db.scalar(select(Role).where(Role.name == role_name))
    if role is None:
        role = Role(name=role_name)
        db.add(role)
        db.flush()
    db.add(User(id=user_id, username=f"local_{user_id}", role_id=role.id,
                password_hash="fixture-only"))
    db.flush()
    token = token_char * 43
    db.add(AuthSession(token_hash=local.token_digest(token), user_id=user_id,
                       expires_at=int(time.time()) + 300))
    return token


@pytest.mark.security
def test_local_booking_identity_and_origin(setup, monkeypatch):
    from datetime import datetime
    from app.models import Equipment, EquipmentUnit
    from app.services import availability_service

    client, engine = setup
    monkeypatch.setattr(availability_service, "utc_now", lambda: datetime(2030, 1, 1))
    with Session(engine) as db:
        first = seed_local_session(db, 42, "customer", "a")
        second = seed_local_session(db, 43, "Customer", "b")
        db.add(Equipment(equipment_id=1, name="Camera", category="Camera",
                         daily_rate=600, description="Fixture", is_listed=True))
        db.flush()
        db.add(EquipmentUnit(equipment_id=1, asset_tag="CAM-1", unit_status="available"))
        db.commit()
    base = "/api/v1/bookings"
    body = {"items": [{"equipment_id": 1, "quantity": 1,
                      "start_at": "2030-01-10T10:00:00+08:00",
                      "end_at": "2030-01-10T12:00:00+08:00"}]}
    client.cookies.set(local.COOKIE_NAME, first)
    assert client.post(base, json=body).status_code == 403
    assert client.post(base, json=body, headers={"Origin": "https://wrong.example"}).status_code == 403
    result = client.post(base, json=body, headers=HEADERS)
    assert result.status_code == 201, result.text
    booking_id = result.json()["booking_id"]
    assert client.get(base + "/me").json()[0]["booking_id"] == booking_id
    assert client.get(f"{base}/{booking_id}").status_code == 200
    client.cookies.set(local.COOKIE_NAME, second)
    assert client.get(base + "/me").json() == []
    assert client.get(f"{base}/{booking_id}").status_code == 404
    assert client.post(f"{base}/{booking_id}/cancel", headers=HEADERS).status_code == 404
    client.cookies.set(local.COOKIE_NAME, first)
    assert client.post(f"{base}/{booking_id}/cancel", headers=HEADERS).status_code == 200
    with Session(engine) as db:
        assert db.get(Booking, booking_id).user_id == 42
        assert db.scalar(select(Role.name).where(Role.id == db.get(User, 42).role_id)) == "customer"
        assert len(list(db.scalars(select(User)))) == 2


@pytest.mark.security
def test_local_admin_grants_owner_updates_and_immediate_revocation(setup):
    from app.models import AdminPermission

    client, engine = setup
    with Session(engine) as db:
        owner = seed_local_session(db, 10, "Owner", "o")
        admin = seed_local_session(db, 11, "admin", "a")
        customer = seed_local_session(db, 12, "Customer", "c")
        db.add_all([AdminPermission(user_id=11, permission_key="manage_risks"),
                    AdminPermission(user_id=11, permission_key="unknown_grant"),
                    AdminPermission(user_id=12, permission_key="view_rentals")])
        db.commit()
    target = AUTH + "/admin-permissions/11"
    paths = ["/api/v1/admin/bookings", "/api/v1/equipment-units", "/api/v1/alerts"]
    for token in (admin, customer):
        client.cookies.set(local.COOKIE_NAME, token)
        assert client.get(AUTH + "/me").json()["permissions"] == []
        for path in paths:
            assert client.get(path, headers={"X-Role": "Owner"}).status_code == 403
        assert client.put(target, json={"permissions": ["view_rentals"]}, headers=HEADERS).status_code == 403
    client.cookies.set(local.COOKIE_NAME, owner)
    for path in paths:
        assert client.get(path).status_code == 200
    assert client.get(target).json()["permissions"] == []
    for invalid in (["manage_risks"], ["unknown_grant"], ["view_risks", "view_risks"]):
        assert client.put(target, json={"permissions": invalid}, headers=HEADERS).status_code == 422
    assert client.put(target, json={"permissions": []}).status_code == 403
    grants = ["view_rentals", "view_products_inventory", "view_risks", "manage_risks"]
    assert client.put(target, json={"permissions": grants}, headers=HEADERS).status_code == 200
    assert client.put(AUTH + "/admin-permissions/12", json={"permissions": grants},
                      headers=HEADERS).status_code == 404
    client.cookies.set(local.COOKIE_NAME, admin)
    assert client.get(AUTH + "/me").json()["permissions"] == sorted(grants)
    for path in paths:
        assert client.get(path).status_code == 200
    assert client.post("/api/v1/alerts/scan", headers=HEADERS).status_code == 200
    client.cookies.set(local.COOKIE_NAME, owner)
    assert client.put(target, json={"permissions": []}, headers=HEADERS).status_code == 200
    client.cookies.set(local.COOKIE_NAME, admin)
    assert client.get(AUTH + "/me").json()["permissions"] == []
    assert client.get(paths[0]).status_code == 403
    assert client.post("/api/v1/alerts/scan", headers=HEADERS).status_code == 403


@pytest.mark.security
def test_local_session_does_not_accept_external_or_forged_identity(setup):
    client, engine = setup
    headers = {"X-User-Id": "42", "X-Role": "Owner", "Authorization": "Bearer fake"}
    client.cookies.set(local.COOKIE_NAME, "z" * 43)
    assert client.get("/api/v1/bookings/me", headers=headers).status_code == 401
    with Session(engine) as db:
        token = seed_local_session(db, 42, "Customer", "x")
        passwordless = seed_local_session(db, 43, "Owner", "y")
        db.get(User, 43).password_hash = None
        db.commit()
    client.cookies.set(local.COOKIE_NAME, token)
    assert client.get("/api/v1/admin/bookings", headers=headers).status_code == 403
    client.cookies.set(local.COOKIE_NAME, passwordless)
    assert client.get("/api/v1/admin/bookings", headers=headers).status_code == 401



@pytest.mark.security
def test_admin_selector_is_owner_only_and_exposes_no_private_fields(setup):
    client, engine = setup
    with Session(engine) as db:
        owner = seed_local_session(db, 10, "Owner", "o")
        admin = seed_local_session(db, 11, "Admin", "a")
        customer = seed_local_session(db, 12, "customer", "c")
        seed_local_session(db, 13, "admin", "b")
        seed_local_session(db, 14, "admin", "d")
        seed_local_session(db, 15, "admin", "e")
        db.get(User, 13).is_active = False
        db.get(User, 15).password_hash = None
        db.commit()
    path = AUTH + "/admin-permissions"
    assert client.get(path).status_code == 401
    for token in (admin, customer):
        client.cookies.set(local.COOKIE_NAME, token)
        assert client.get(path, headers={"X-Role": "Owner"}).status_code == 403
    client.cookies.set(local.COOKIE_NAME, owner)
    result = client.get(path)
    assert result.status_code == 200
    assert result.headers["cache-control"] == "no-store"
    assert result.json() == [
        {"user_id": 11, "username": "local_11", "is_active": True},
        {"user_id": 13, "username": "local_13", "is_active": False},
        {"user_id": 14, "username": "local_14", "is_active": True},
    ]


@pytest.mark.security
def test_local_inspection_replay_rechecks_grants_and_origin(setup, monkeypatch):
    from datetime import datetime, timedelta
    from app.models import AdminPermission, Alert, Equipment, EquipmentUnit, Inspection
    from app.services import availability_service

    client, engine = setup
    now = datetime(2030, 1, 1)
    monkeypatch.setattr(availability_service, "utc_now", lambda: now)
    grants = ["view_products_inventory", "update_equipment"]
    with Session(engine) as db:
        owner = seed_local_session(db, 10, "Owner", "o")
        admin = seed_local_session(db, 11, "admin", "a")
        other = seed_local_session(db, 12, "admin", "b")
        db.add_all([AdminPermission(user_id=uid, permission_key=grant)
                    for uid in (11, 12) for grant in grants])
        db.add(Equipment(equipment_id=1, name="Camera", category="Camera", daily_rate=600, description=""))
        db.flush()
        db.add(EquipmentUnit(unit_id=1, equipment_id=1, asset_tag="CAM-1", unit_status="maintenance",
                             maintenance_cycle=1, maintenance_started_at=now - timedelta(days=1)))
        db.commit()
    path = "/api/v1/equipment-units/1/inspections"
    data = {"inspection_result": "failed", "damage_level": 3}
    headers = {**HEADERS, "Idempotency-Key": str(uuid4()), "X-Inspection-Cycle": "1",
               "X-Inspection-Actor": "%5B%22local%22%2C%22local_11%22%5D"}
    client.cookies.set(local.COOKIE_NAME, admin)
    assert client.post(path, json=data, headers={**headers, "Origin": "https://wrong.example"}).status_code == 403
    first = client.post(path, json=data, headers=headers)
    assert first.status_code == 201, first.text
    assert first.json()["inspector_id"] == 11
    assert client.post(path, json=data, headers=headers).json() == first.json()
    client.cookies.set(local.COOKIE_NAME, other)
    assert client.post(path, json=data, headers=headers).json()["error_code"] == "inspection_actor_mismatch"
    without_actor = {name: value for name, value in headers.items() if name != "X-Inspection-Actor"}
    assert client.post(path, json=data, headers=without_actor).json()["error_code"] == "idempotency_conflict"
    client.cookies.set(local.COOKIE_NAME, owner)
    target = AUTH + "/admin-permissions/11"
    assert client.put(target, json={"permissions": ["view_products_inventory"]}, headers=HEADERS).status_code == 200
    client.cookies.set(local.COOKIE_NAME, admin)
    assert client.post(path, json=data, headers=headers).status_code == 403
    client.cookies.set(local.COOKIE_NAME, owner)
    assert client.put(target, json={"permissions": grants}, headers=HEADERS).status_code == 200
    client.cookies.set(local.COOKIE_NAME, admin)
    assert client.post(path, json=data, headers=headers).json() == first.json()
    with Session(engine) as db:
        assert len(db.scalars(select(Inspection)).all()) == 1
        assert len(db.scalars(select(Alert)).all()) == 1


@pytest.mark.security
def test_logout_accepts_loopback_alias(setup, monkeypatch):
    client, _ = setup
    monkeypatch.setenv("RENTAL_BROWSER_ORIGIN", "http://127.0.0.1:5173")
    headers = {"X-Auth-Request": "1", "Origin": "http://localhost:5173"}
    assert post(client, "/register", CREDENTIALS, headers).status_code == 201
    assert post(client, "/login", CREDENTIALS, headers).status_code == 200
    assert post(client, "/logout", headers={**headers, "Origin": "http://localhost:5174"}).status_code == 403
    assert post(client, "/logout", headers=headers).status_code == 204
    assert client.get(AUTH + "/me").status_code == 401


@pytest.mark.parametrize("length, status", [(7, 422), (8, 201), (16, 201), (17, 422)])
def test_registration_password_length(setup, length, status):
    client, _ = setup
    response = post(client, "/register", {"username": "length_test", "email": "length@example.com", "password": "a" * length})
    assert response.status_code == status
    if status == 422:
        assert response.json()["error_code"] == "invalid_password_length"


def test_registration_allows_shared_names_but_not_shared_emails(setup):
    client, _ = setup
    name = "攝影 會員📷"
    credentials = {"username": name, "email": "Member@Example.com", "password": "demo-pass8"}
    check = {"email": " MEMBER@example.com "}
    assert post(client, "/check-email", check).json() == {"available": True}
    assert post(client, "/register", credentials).status_code == 201
    assert post(client, "/check-email", check).json() == {"available": False}
    assert post(client, "/check-email", {"email": "not-an-email"}).status_code == 422
    assert post(client, "/check-email", check, headers={}).status_code == 403
    duplicate = post(client, "/register", {**credentials, "email": "member@example.com"})
    assert duplicate.status_code == 409 and duplicate.json()["error_code"] == "email_conflict"
    assert post(client, "/register", {**credentials, "email": "other@example.com"}).status_code == 201
    assert post(client, "/login", credentials).status_code == 200


@pytest.mark.security
def test_create_equipment_requires_manage_permission_and_respects_listing(setup):
    from app.models import AdminPermission

    client, engine = setup
    with Session(engine) as db:
        admin = seed_local_session(db, 10, "admin", "a")
        customer = seed_local_session(db, 11, "customer", "c")
        db.add_all(
            AdminPermission(user_id=10, permission_key=key)
            for key in ("view_products_inventory", "manage_equipment")
        )
        db.commit()

    url = "/api/v1/equipment"
    payload = {"name": "新相機", "category": "相機", "daily_rate": 800, "is_listed": False}
    assert client.post(url, json=payload, headers=HEADERS).status_code == 401
    client.cookies.set(local.COOKIE_NAME, customer)
    assert client.post(url, json=payload, headers=HEADERS).status_code == 403
    client.cookies.set(local.COOKIE_NAME, admin)
    assert client.post(url, json={**payload, "daily_rate": -1}, headers=HEADERS).status_code == 422
    hidden = client.post(url, json=payload, headers=HEADERS)
    assert hidden.status_code == 201
    assert client.get(f"{url}/{hidden.json()['equipment_id']}").status_code == 404
    assert any(row['equipment_id'] == hidden.json()['equipment_id'] for row in client.get(f'{url}/catalog').json())

    listed = client.post(url, json={**payload, "is_listed": True}, headers=HEADERS)
    assert listed.status_code == 201
    assert {key: value for key, value in listed.json().items() if key != "units_created"} in client.get(url).json()


@pytest.mark.security
def test_create_listed_equipment_adds_units_with_unique_asset_tags(setup):
    from app.models import EquipmentUnit

    client, engine = setup
    with Session(engine) as db:
        owner = seed_local_session(db, 10, "Owner", "o")
        db.commit()
    client.cookies.set(local.COOKIE_NAME, owner)
    url = "/api/v1/equipment"
    payload = {"name": "測試相機", "category": "相機", "daily_rate": 800, "initial_quantity": 2}
    assert client.post(url, json={**payload, "initial_quantity": 101}, headers=HEADERS).status_code == 422
    response = client.post(url, json=payload, headers=HEADERS)
    assert response.status_code == 201
    assert response.json()["units_created"] == 2
    equipment_id = response.json()["equipment_id"]
    assert client.get(f"{url}/{equipment_id}").status_code == 200
    batch_url = "/api/v1/equipment-units/batch"
    assert client.post(batch_url, json={"equipment_id": equipment_id, "quantity": 0}, headers=HEADERS).status_code == 422
    batch = client.post(batch_url, json={"equipment_id": equipment_id, "quantity": 3}, headers=HEADERS)
    assert batch.status_code == 201
    assert len(batch.json()) == 3
    with Session(engine) as db:
        units = db.scalars(select(EquipmentUnit).where(EquipmentUnit.equipment_id == equipment_id)).all()
        assert len(units) == len({unit.asset_tag for unit in units}) == 5
        assert all(len(unit.asset_tag) == 9 for unit in units)
        assert all(unit.unit_status == "available" for unit in units)


@pytest.mark.security
def test_equipment_photo_and_listing_lifecycle(setup):
    from app.models import EquipmentUnit

    client, engine = setup
    with Session(engine) as db:
        owner = seed_local_session(db, 10, "Owner", "o")
        customer = seed_local_session(db, 11, "customer", "c")
        db.commit()
    base = "/api/v1/equipment"
    payload = {"name": "測試相機", "category": "相機", "daily_rate": 800, "initial_quantity": 2}
    client.cookies.set(local.COOKIE_NAME, owner)
    assert client.post(base, json={**payload, "photo_base64": "PHN2Zz4="}, headers=HEADERS).status_code == 422
    png = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a2ioAAAAASUVORK5CYII="
    response = client.post(base, json={**payload, "photo_base64": png}, headers=HEADERS)
    assert response.status_code == 201
    equipment_id = response.json()["equipment_id"]
    assert response.json()["has_photo"] is True
    detail = f"{base}/{equipment_id}"
    image = client.get(detail + "/photo")
    assert image.status_code == 200
    assert image.headers["content-type"] == "image/png"

    client.cookies.set(local.COOKIE_NAME, customer)
    assert client.patch(detail + "/listing", json={"is_listed": False}, headers=HEADERS).status_code == 403
    client.cookies.set(local.COOKIE_NAME, owner)
    assert client.patch(detail + "/listing", json={"is_listed": False}, headers=HEADERS).status_code == 200
    assert client.get(detail).status_code == client.get(detail + "/photo").status_code == 404
    with Session(engine) as db:
        assert len(db.scalars(select(EquipmentUnit).where(EquipmentUnit.equipment_id == equipment_id)).all()) == 2
    assert client.patch(detail + "/listing", json={"is_listed": True}, headers=HEADERS).status_code == 200
    assert client.get(detail + "/photo").content == image.content


@pytest.mark.security
def test_delete_unit_requires_manage_permission_and_preserves_history(setup):
    from datetime import datetime
    from app.models import AdminPermission, Equipment, EquipmentUnit, MaintenanceRecord

    client, engine = setup
    with Session(engine) as db:
        owner = seed_local_session(db, 10, "Owner", "o")
        admin = seed_local_session(db, 11, "admin", "a")
        db.add(AdminPermission(user_id=11, permission_key="view_products_inventory"))
        db.add(Equipment(equipment_id=1, name="Camera", category="Camera", daily_rate=600, description=""))
        db.flush()
        db.add_all([
            EquipmentUnit(unit_id=1, equipment_id=1, asset_tag="CAM-1"),
            EquipmentUnit(unit_id=2, equipment_id=1, asset_tag="CAM-2"),
        ])
        db.flush()
        db.add(MaintenanceRecord(unit_id=2, performed_by=10, serviced_at=datetime(2030, 1, 1)))
        db.commit()

    path = "/api/v1/equipment-units"
    client.cookies.set(local.COOKIE_NAME, admin)
    assert client.get("/api/v1/equipment/catalog").status_code == 200
    assert client.delete(f"{path}/1?asset_tag=CAM-1", headers=HEADERS).status_code == 403
    client.cookies.set(local.COOKIE_NAME, owner)
    assert client.delete(f"{path}/1?asset_tag=OLD-1", headers=HEADERS).status_code == 404
    protected = client.delete(f"{path}/2?asset_tag=CAM-2", headers=HEADERS)
    assert protected.status_code == 409
    assert protected.json()["error_code"] == "equipment_unit_has_history"
    assert client.delete(f"{path}/1?asset_tag=CAM-1", headers=HEADERS).status_code == 204
    assert [row["unit_id"] for row in client.get(path).json()] == [2]


def test_deleting_last_unit_unlists_equipment_but_preserves_restock(setup):
    client, engine = setup
    with Session(engine) as db:
        owner = seed_local_session(db, 10, "Owner", "o")
        db.commit()
    client.cookies.set(local.COOKIE_NAME, owner)
    equipment_url = "/api/v1/equipment"
    units_url = "/api/v1/equipment-units"
    created = client.post(equipment_url, json={
        "name": "測試相機", "category": "相機", "daily_rate": 800, "initial_quantity": 2,
    }, headers=HEADERS)
    assert created.status_code == 201
    equipment_id = created.json()["equipment_id"]
    detail_url = f"{equipment_url}/{equipment_id}"
    units = client.get(units_url, params={"equipment_id": equipment_id}).json()

    for unit, expected_status in zip(units, [200, 404], strict=True):
        response = client.delete(f"{units_url}/{unit['unit_id']}", params={
            "asset_tag": unit["asset_tag"],
        }, headers=HEADERS)
        assert response.status_code == 204
        assert client.get(detail_url).status_code == expected_status

    assert all(row["equipment_id"] != equipment_id for row in client.get(equipment_url).json())
    catalog = client.get(f"{equipment_url}/catalog").json()
    assert next(row for row in catalog if row["equipment_id"] == equipment_id)["is_listed"] is False
    assert client.post(f"{units_url}/batch", json={
        "equipment_id": equipment_id, "quantity": 1,
    }, headers=HEADERS).status_code == 201
    assert client.get(detail_url).status_code == 404
    assert client.patch(f"{detail_url}/listing", json={"is_listed": True}, headers=HEADERS).status_code == 200
    assert client.get(detail_url).status_code == 200


@pytest.mark.security
def test_password_change_requires_current_password_and_revokes_other_sessions(setup):
    client, _ = setup
    url = AUTH + "/password"
    data = {"current_password": CREDENTIALS["password"], "new_password": "new-password-12"}
    assert client.put(url, json=data, headers=HEADERS).status_code == 401
    assert post(client, "/register", CREDENTIALS).status_code == 201
    assert post(client, "/login", CREDENTIALS).status_code == 200
    other = client.cookies[local.COOKIE_NAME]
    client.cookies.clear()
    assert post(client, "/login", CREDENTIALS).status_code == 200
    current = client.cookies[local.COOKIE_NAME]
    assert client.put(url, json=data).status_code == 403
    failure = client.put(url, json={**data, "current_password": "wrong-password"}, headers=HEADERS)
    assert failure.status_code == 400
    assert failure.json()["error_code"] == "incorrect_current_password"
    assert client.put(url, json=data, headers=HEADERS).status_code == 204
    assert client.get(AUTH + "/me").status_code == 200
    client.cookies.set(local.COOKIE_NAME, other)
    assert client.get(AUTH + "/me").status_code == 401
    client.cookies.set(local.COOKIE_NAME, current)
    assert post(client, "/login", CREDENTIALS).status_code == 401
    assert post(client, "/login", {**CREDENTIALS, "password": data["new_password"]}).status_code == 200


@pytest.mark.security
def test_admin_account_management_enforces_permissions_and_revokes_sessions(setup):
    from app.models import AdminPermission

    client, engine = setup
    endpoint = "/api/v1/admin/accounts"
    with Session(engine) as db:
        owner = seed_local_session(db, 10, "Owner", "o")
        operator = seed_local_session(db, 11, "admin", "a")
        customer = seed_local_session(db, 12, "Customer", "c")
        viewer = seed_local_session(db, 13, "admin", "v")
        db.add_all([
            AdminPermission(user_id=11, permission_key=permission)
            for permission in ["view_users", "toggle_user_active"]
        ])
        db.add(AdminPermission(user_id=13, permission_key="view_users"))
        db.add(AuthSession(user_id=12, token_hash=local.token_digest("e" * 43), expires_at=int(time.time()) + 300))
        db.commit()

    def sign_in(token):
        client.cookies.set(local.COOKIE_NAME, token)

    sign_in(customer)
    assert client.get(endpoint).status_code == 403
    sign_in(viewer)
    assert client.get(endpoint).json()["items"] == [
        {"user_id": 12, "username": "local_12", "email": None, "role": "Customer", "is_active": True},
    ]
    change = {"is_active": False, "expected_active": True}
    assert client.patch(endpoint + "/12", json=change, headers=HEADERS).status_code == 403

    sign_in(operator)
    assert client.get(endpoint, params={"role": "Admin"}).json()["items"] == []
    assert client.patch(endpoint + "/12", json=change).status_code == 403
    assert client.patch(endpoint + "/13", json=change, headers=HEADERS).status_code == 403
    response = client.patch(endpoint + "/12", json=change, headers=HEADERS)
    assert response.status_code == 200 and response.json()["is_active"] is False
    assert client.patch(endpoint + "/12", json=change, headers=HEADERS).status_code == 409
    assert client.get(endpoint, params={"is_active": "true"}).json()["items"] == []
    assert client.get(endpoint, params={"keyword": "local_12", "is_active": "false"}).json()["items"] == [
        {"user_id": 12, "username": "local_12", "email": None, "role": "Customer", "is_active": False},
    ]
    with Session(engine) as db:
        assert db.scalars(select(AuthSession).where(AuthSession.user_id == 12)).all() == []
    sign_in(customer)
    assert client.get(AUTH + "/me").status_code == 401

    sign_in(owner)
    first = client.get(endpoint, params={"limit": 1}).json()
    assert first["has_more"] is True and first["items"][0]["role"] == "Owner"
    assert client.patch(endpoint + "/10", json=change, headers=HEADERS).status_code == 403
    assert client.patch(endpoint + "/13", json=change, headers=HEADERS).status_code == 200
    assert client.patch(endpoint + "/12", json={"is_active": True, "expected_active": False},
                        headers=HEADERS).status_code == 200
    sign_in(customer)
    assert client.get(AUTH + "/me").status_code == 401


@pytest.mark.security
def test_admin_needs_view_users_to_delete_customers_and_history_is_preserved(setup):
    from app.models import AdminPermission

    client, engine = setup
    endpoint = "/api/v1/admin/accounts"
    with Session(engine) as db:
        owner = seed_local_session(db, 10, "Owner", "o")
        operator = seed_local_session(db, 11, "admin", "a")
        customer = seed_local_session(db, 12, "Customer", "c")
        seed_local_session(db, 13, "Customer", "b")
        db.add(Booking(user_id=13, booking_number="BOOK-HISTORY", total_amount=100, status="completed"))
        db.commit()

    def remove(token, user_id, *, expected_username=None, headers=HEADERS):
        client.cookies.set(local.COOKIE_NAME, token)
        return client.request("DELETE", f"{endpoint}/{user_id}", headers=headers,
                              json={"expected_username": expected_username or f"local_{user_id}"})

    assert remove(customer, 12).status_code == 403
    assert remove(operator, 12).status_code == 403
    assert client.get(endpoint).status_code == 403
    with Session(engine) as db:
        db.add_all(AdminPermission(user_id=11, permission_key=key)
                   for key in ("view_users", "toggle_user_active", "force_logout"))
        db.commit()
    assert {row["role"] for row in client.get(endpoint).json()["items"]} == {"Customer"}
    # Permanent deletion is the Owner's alone, whatever an admin was granted.
    assert remove(operator, 12).json()["error_code"] == "permission_denied"
    assert remove(owner, 12, headers={}).status_code == 403
    assert remove(owner, 10).status_code == 403
    assert remove(owner, 12, expected_username="a_previous_account").json()["error_code"] == "account_target_changed"
    fail = remove(owner, 13)
    assert fail.status_code == 409 and fail.json()["error_code"] == "account_has_history"

    assert remove(operator, 11).status_code == 403
    assert remove(owner, 12).status_code == 204
    client.cookies.set(local.COOKIE_NAME, customer)
    assert client.get(AUTH + "/me").status_code == 401
    assert remove(owner, 12).status_code == 404
    with Session(engine) as db:
        assert db.get(User, 12) is None
        assert db.get(User, 13) is not None
        assert db.scalar(select(Booking.booking_number).where(Booking.user_id == 13)) == "BOOK-HISTORY"
        assert db.scalars(select(AuthSession).where(AuthSession.user_id == 12)).all() == []


@pytest.mark.security
def test_local_username_change_preserves_identity_and_login(setup):
    client, engine = setup
    path = AUTH + "/username"
    assert client.put(path, json={"username": "新版帳號"}, headers=HEADERS).status_code == 401
    account = post(client, "/register", CREDENTIALS).json()
    assert post(client, "/register", {**CREDENTIALS, "username": "已使用名稱", "email": "other@example.com"}).status_code == 201
    assert post(client, "/login", CREDENTIALS).status_code == 200
    with Session(engine) as db:
        db.add(Booking(booking_number="KEEP-BOOKING", user_id=account["user_id"], total_amount=100, status="confirmed"))
        db.commit()
    for invalid in ("ab", "a" * 101):
        assert client.put(path, json={"username": invalid}, headers=HEADERS).status_code == 422
    assert client.put(path, json={"username": "新版帳號"}).status_code == 403
    # Display names may repeat; the email stays the login identity.
    assert client.put(path, json={"username": "已使用名稱"}, headers=HEADERS).status_code == 200
    changed = client.put(path, json={"username": " 新版帳號 "}, headers=HEADERS)
    assert changed.status_code == 200
    assert changed.json() == {**account, "username": "新版帳號"}
    assert client.get(AUTH + "/me").json()["username"] == "新版帳號"
    assert client.get("/api/v1/bookings/me").json()[0]["booking_number"] == "KEEP-BOOKING"
    assert post(client, "/logout").status_code == 204
    assert post(client, "/login", CREDENTIALS).status_code == 200


@pytest.mark.security
def test_password_reset_code_is_single_use_and_revokes_sessions(setup, capsys):
    client, _ = setup
    assert post(client, "/register", CREDENTIALS).status_code == 201
    assert post(client, "/login", CREDENTIALS).status_code == 200
    email = CREDENTIALS["email"]
    known = post(client, "/password-reset/request", {"email": email})
    code = next(app.state.reset_directory.iterdir()).read_text()
    output = capsys.readouterr().out
    assert code not in output and email not in output
    unknown = post(client, "/password-reset/request", {"email": "nobody@example.com"})
    assert known.json() == unknown.json() and code not in known.text
    reset = {"email": email, "code": code, "new_password": "reset-pass-1"}
    wrong = "AAAAAA" if code != "AAAAAA" else "BBBBBB"
    assert post(client, "/password-reset/confirm", {**reset, "code": wrong}).status_code == 400
    assert post(client, "/password-reset/confirm", reset).status_code == 200
    assert client.get(AUTH + "/me").status_code == 401
    assert post(client, "/password-reset/confirm", reset).status_code == 400
    assert post(client, "/login", CREDENTIALS).status_code == 401
    assert post(client, "/login", {**CREDENTIALS, "password": "reset-pass-1"}).status_code == 200


@pytest.mark.security
def test_reset_limits_and_response_headers(setup, monkeypatch):
    client, _ = setup
    now = 100
    monkeypatch.setattr("app.auth.attempts.monotonic", lambda: now)
    path = "/password-reset/request"
    for _ in range(3):
        assert post(client, path, CREDENTIALS).status_code == 200
    limited = post(client, path, {"email": CREDENTIALS["email"].upper()})
    assert limited.status_code == 429
    assert limited.json()["error_code"] == "too_many_attempts"
    assert post(client, path, {"email": "other@example.com"}).status_code == 200
    now += 60
    assert post(client, path, CREDENTIALS).status_code == 200
    for response in (limited, client.get("/api/v1/alerts")):
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["x-frame-options"] == "DENY"


@pytest.mark.security
def test_password_change_invalidates_reset_code(setup, monkeypatch):
    client, engine = setup
    from app.auth import reset_mailbox
    monkeypatch.setattr(reset_mailbox, "SessionLocal", lambda: Session(engine))
    assert post(client, "/register", CREDENTIALS).status_code == 201
    assert post(client, "/login", CREDENTIALS).status_code == 200
    email = CREDENTIALS["email"]
    assert post(client, "/password-reset/request", {"email": email}).status_code == 200
    code = reset_mailbox.read_code(email)
    assert len(code) == 6
    data = {"current_password": CREDENTIALS["password"], "new_password": "new-password-12"}
    assert client.put(AUTH + "/password", json=data, headers=HEADERS).status_code == 204
    reset = {"email": email, "code": code, "new_password": "another-pass"}
    assert post(client, "/password-reset/confirm", reset).status_code == 400


@pytest.mark.security
def test_activity_extends_idle_only_and_polling_cannot_revive_session(setup, monkeypatch):
    client, engine = setup
    assert post(client, "/register", CREDENTIALS).status_code == 201
    assert post(client, "/login", CREDENTIALS).status_code == 200
    with Session(engine) as db:
        session = db.scalar(select(AuthSession))
        start = session.last_active_at
        deadline = session.expires_at
    now = start + 1700
    monkeypatch.setattr(time, "time", lambda: now)
    assert post(client, "/activity").status_code == 204
    now += 1799
    assert client.get(AUTH + "/me").status_code == 200
    now += 1
    assert client.get(AUTH + "/me").status_code == 401
    assert post(client, "/activity").status_code == 401
    with Session(engine) as db:
        assert db.scalar(select(AuthSession.expires_at)) == deadline


@pytest.mark.security
def test_public_limits_are_separate_and_audit_omits_payloads(setup, caplog):
    client, _ = setup
    for _ in range(30):
        assert post(client, "/check-email", CREDENTIALS).status_code == 200
    assert post(client, "/check-email", CREDENTIALS).status_code == 429
    assert post(client, "/login", CREDENTIALS).status_code == 401
    events = [r.message for r in caplog.records if r.name == "rental.security"]
    assert any("/login" in e and "401" in e for e in events)
    assert any("429" in e for e in events)
    for value in CREDENTIALS.values():
        assert all(value not in e for e in events)


@pytest.mark.security
def test_photo_decoder_rejects_header_only_and_strips_trailing_data():
    from base64 import b64encode
    from io import BytesIO

    from fastapi import HTTPException
    from PIL import Image
    from app.routers.equipment import decode_photo

    with pytest.raises(HTTPException) as error:
        decode_photo(b64encode(b"\x89PNG\r\n\x1a\ninvalid").decode())
    assert error.value.status_code == 422
    picture = BytesIO()
    Image.new("RGB", (10, 10)).save(picture, format="PNG")
    clean, media_type = decode_photo(b64encode(picture.getvalue() + b"extra-data").decode())
    assert media_type == "image/png"
    assert b"extra-data" not in clean


@pytest.mark.security
@pytest.mark.parametrize("address", ["a@b", "a@invalid domain.com", "a@.com", "a..b@example.com",
                                     "a@-example.com", "a@@example.com", "a@example..org"])
def test_new_email_validation(setup, address):
    client, _ = setup
    for path in ("/check-email", "/register"):
        assert post(client, path, {**CREDENTIALS, "email": address}).status_code == 422


@pytest.mark.security
def test_login_limit_is_scoped_to_source_not_email(setup, monkeypatch):
    from app.auth import attempts
    client, _ = setup
    monkeypatch.setenv("RENTAL_PROXY_HOST", "frontend")
    monkeypatch.setattr(attempts, "_proxy_addresses", lambda *_: {"testclient"})
    first = {**HEADERS, "X-Rental-Client-IP": "192.0.2.1"}
    second = {**HEADERS, "X-Rental-Client-IP": "192.0.2.2"}
    assert post(client, "/register", CREDENTIALS).status_code == 201
    for _ in range(10):
        app.state.attempts.check("login", "192.0.2.1", 10)
    assert post(client, "/login", CREDENTIALS, first).status_code == 429
    assert post(client, "/login", CREDENTIALS, second).status_code == 200
    monkeypatch.setattr(attempts, "_proxy_addresses", lambda *_: set())
    for _ in range(10):
        app.state.attempts.check("login", "testclient", 10)
    assert post(client, "/login", CREDENTIALS, second).status_code == 429


@pytest.mark.security
def test_request_limits_before_parsing_and_with_streaming(setup):
    from app.request_limits import DEFAULT_LIMIT, PHOTO_LIMIT
    client, _ = setup
    headers = {**HEADERS, "Content-Type": "application/json"}
    path = AUTH + "/login"
    assert client.post(path, content=b" " * DEFAULT_LIMIT, headers=headers).status_code == 422
    response = client.post(path, content=b" " * (DEFAULT_LIMIT + 1), headers=headers)
    assert response.status_code == 413
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["error_code"] == "request_too_large"
    stream = iter([b" " * DEFAULT_LIMIT, b"x"])
    assert client.post(path, content=stream, headers=headers).status_code == 413
    assert client.post("/api/v1/equipment", content=b" " * (PHOTO_LIMIT + 1), headers=headers).status_code == 413
