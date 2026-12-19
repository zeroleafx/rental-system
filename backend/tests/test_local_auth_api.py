import base64
import hashlib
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
CREDENTIALS = {"username": "customer_a", "password": "example-test-123"}


@pytest.fixture
def setup(tmp_path, monkeypatch):
    engine = make_engine(f"sqlite:///{tmp_path / 'auth.db'}")
    Base.metadata.create_all(engine)

    def test_db():
        with Session(engine) as session:
            yield session

    monkeypatch.setenv("RENTAL_AUTH_MODE", "local")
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
    assert response.json() == {"user_id": 1, "username": "customer_a", "role": "customer"}
    assert response.headers["cache-control"] == "no-store"
    assert post(client, "/register", CREDENTIALS).status_code == 409
    assert post(client, "/login", {**CREDENTIALS, "password": "wrong-password"}).status_code == 401
    response = post(client, "/login", CREDENTIALS)
    assert response.status_code == 200
    assert "HttpOnly" in response.headers["set-cookie"]
    assert "SameSite=strict" in response.headers["set-cookie"]
    first = client.cookies[local.COOKIE_NAME]
    assert client.get(AUTH + "/me").json() == {"username": "customer_a", "role": "Customer", "permissions": []}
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
    result = post(client, "/login", {"username": "a", "password": password})
    assert result.status_code == 422
    assert password not in result.text
    assert result.json()["error_code"] == "validation_error"
    assert result.headers["cache-control"] == "no-store"


@pytest.mark.security
def test_legacy_hash_uses_exact_existing_identity_and_never_links_external_row(setup):
    client, engine = setup
    salt = "synthetictestsalt"
    enc = base64.b64encode(hashlib.pbkdf2_hmac("sha256", CREDENTIALS["password"].encode(),
                                             salt.encode(), 100_000)).decode()
    encoded = f"pbkdf2_sha256$100000${salt}${enc}"
    with Session(engine) as db:
        role = Role(name="Customer")
        db.add(role)
        db.flush()
        db.add_all([User(id=42, username="customer_a", password_hash=encoded, role_id=role.id),
                    User(id=43, username="external_account", external_user_id="external-43",
                         password_hash=encoded, role_id=role.id),
                    User(id=44, username="no_password", role_id=role.id)])
        db.flush()
        db.add(Booking(booking_id=80, booking_number="B80", user_id=42, total_amount=123))
        db.commit()
    result = post(client, "/login", CREDENTIALS)
    assert result.status_code == 200
    assert result.json()["user_id"] == 42
    for name in ("external_account", "no_password", "missing"):
        result = post(client, "/login", {**CREDENTIALS, "username": name})
        assert result.status_code == 401
        assert result.json()["error_code"] == "invalid_credentials"
    assert post(client, "/register", {**CREDENTIALS, "username": "external_account"}).status_code == 409
    with Session(engine) as db:
        assert db.get(User, 43).external_user_id == "external-43"
        assert db.get(User, 42).password_hash == encoded
        assert db.get(Booking, 80).user_id == 42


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
    assert client.get(AUTH + "/me").json() == {"username": "local_admin", "role": "Admin", "permissions": []}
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
def test_mode_switch_no_fallback_and_cookie_secure(setup, monkeypatch):
    client, _ = setup
    monkeypatch.setenv("RENTAL_AUTH_MODE", "django")
    assert post(client, "/login", CREDENTIALS).status_code == 503
    monkeypatch.setenv("RENTAL_AUTH_MODE", "local")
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
        assert db.get(User, 42).external_user_id is None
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
    client.cookies.set("rental_account_session", "a" * 32)
    assert client.get("/api/v1/bookings/me", headers=headers).status_code == 401
    with Session(engine) as db:
        token = seed_local_session(db, 42, "Owner", "x")
        db.get(User, 42).external_user_id = "external-42"
        db.commit()
    client.cookies.set(local.COOKIE_NAME, token)
    assert client.get("/api/v1/admin/bookings", headers=headers).status_code == 401


@pytest.mark.security
def test_auth_mode_is_public_minimal_and_fail_closed(setup, monkeypatch):
    client, _ = setup
    result = client.get(AUTH + "/mode")
    assert result.json() == {"mode": "local"}
    assert result.headers["cache-control"] == "no-store"
    monkeypatch.setenv("RENTAL_AUTH_MODE", "unknown")
    assert client.get(AUTH + "/mode").status_code == 503
    monkeypatch.setenv("RENTAL_AUTH_MODE", "local")
    monkeypatch.setenv("RENTAL_BROWSER_ORIGIN", "http://not-loopback.example")
    assert client.get(AUTH + "/mode").status_code == 503
    monkeypatch.setenv("RENTAL_AUTH_MODE", "django")
    monkeypatch.setenv("RENTAL_BROWSER_ORIGIN", ORIGIN)
    monkeypatch.setenv("RENTAL_ACCOUNT_AUTH_URL", "http://account:8000/internal/auth/session/")
    monkeypatch.setenv("RENTAL_ACCOUNT_SERVICE_TOKEN", "t" * 64)
    assert client.get(AUTH + "/mode").json() == {"mode": "django"}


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
        db.get(User, 14).external_user_id = "external-14"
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
    response = post(client, "/register", {"username": "length_test", "password": "a" * length})
    assert response.status_code == status
    if status == 422:
        assert response.json()["error_code"] == "invalid_password_length"


def test_registration_allows_unicode_and_checks_duplicate_username(setup):
    client, _ = setup
    name = "攝影 會員📷"
    assert post(client, "/check-username", {"username": name}).json() == {"available": True}
    credentials = {"username": name, "password": "demo-pass8"}
    assert post(client, "/register", credentials).status_code == 201
    assert post(client, "/check-username", {"username": name}).json() == {"available": False}
    assert post(client, "/register", credentials).status_code == 409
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
        {"user_id": 12, "username": "local_12", "role": "Customer", "is_active": True},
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
        {"user_id": 12, "username": "local_12", "role": "Customer", "is_active": False},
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
def test_admin_can_delete_customers_without_an_explicit_grant_and_preserves_history(setup):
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
    client.cookies.set(local.COOKIE_NAME, operator)
    assert {row["role"] for row in client.get(endpoint).json()["items"]} == {"Customer"}
    assert remove(owner, 12, headers={}).status_code == 403
    assert remove(owner, 10).status_code == 403
    assert remove(owner, 12, expected_username="a_previous_account").json()["error_code"] == "account_target_changed"
    fail = remove(operator, 13)
    assert fail.status_code == 409 and fail.json()["error_code"] == "account_has_history"

    assert remove(operator, 11).status_code == 403
    assert remove(operator, 12).status_code == 204
    client.cookies.set(local.COOKIE_NAME, customer)
    assert client.get(AUTH + "/me").status_code == 401
    assert remove(owner, 12).status_code == 404
    with Session(engine) as db:
        assert db.get(User, 12) is None
        assert db.get(User, 13) is not None
        assert db.scalar(select(Booking.booking_number).where(Booking.user_id == 13)) == "BOOK-HISTORY"
        assert db.scalars(select(AuthSession).where(AuthSession.user_id == 12)).all() == []


@pytest.mark.security
def test_local_username_change_preserves_identity_and_rejects_duplicates(setup):
    client, engine = setup
    path = AUTH + "/username"
    assert client.put(path, json={"username": "新版帳號"}, headers=HEADERS).status_code == 401
    account = post(client, "/register", CREDENTIALS).json()
    assert post(client, "/register", {**CREDENTIALS, "username": "已使用名稱"}).status_code == 201
    assert post(client, "/login", CREDENTIALS).status_code == 200
    with Session(engine) as db:
        db.add(Booking(booking_number="KEEP-BOOKING", user_id=account["user_id"], total_amount=100, status="confirmed"))
        db.commit()
    for invalid in ("ab", "a" * 101):
        assert client.put(path, json={"username": invalid}, headers=HEADERS).status_code == 422
    assert client.put(path, json={"username": "新版帳號"}).status_code == 403
    duplicate = client.put(path, json={"username": "已使用名稱"}, headers=HEADERS)
    assert duplicate.status_code == 409 and duplicate.json()["error_code"] == "username_conflict"
    changed = client.put(path, json={"username": " 新版帳號 "}, headers=HEADERS)
    assert changed.status_code == 200
    assert changed.json() == {**account, "username": "新版帳號"}
    assert client.get(AUTH + "/me").json()["username"] == "新版帳號"
    assert client.get("/api/v1/bookings/me").json()[0]["booking_number"] == "KEEP-BOOKING"
    assert post(client, "/logout").status_code == 204
    assert post(client, "/login", CREDENTIALS).status_code == 401
    assert post(client, "/login", {**CREDENTIALS, "username": "新版帳號"}).status_code == 200
