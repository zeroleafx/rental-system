from datetime import datetime, timedelta, timezone
import os
import subprocess

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.auth.provider import AuthProvider, get_auth_provider
from app.auth.schemas import AuthenticatedUser, UserRole
from app.database import Base, get_db, make_engine
from app.models import Alert, Booking, Equipment, EquipmentMaintenancePolicy, EquipmentUnit, Inspection, MaintenancePolicy, MaintenanceRecord, Rental, RentalEvent, Role, User
from app.routers.maintenance_risks import router
from app.routers.risks import router as alerts_router
from app.services import availability_service
from app.services.user_service import get_or_create_role
from app.services.maintenance_risk_service import assessment
from app.services.risk_events import scan_risks

NOW = datetime(2026, 12, 8, 12)
POLICY = "/api/v1/maintenance-policies"
UNIT = "/api/v1/equipment-units/1"
RECORD = UNIT + "/maintenance-records"
ASSESS = UNIT + "/risk-assessment"


def iso(value):
    return value.replace(tzinfo=timezone.utc).isoformat()


class Provider(AuthProvider):
    def __init__(self, identity):
        self.identity = identity

    def authenticate(self, request):
        return self.identity


@pytest.fixture
def setup(tmp_path, monkeypatch):
    engine = make_engine(f"sqlite:///{tmp_path / 'test.db'}")
    Base.metadata.create_all(engine)
    monkeypatch.setattr(availability_service, "utc_now", lambda: NOW)
    with Session(engine) as db:
        db.add_all([Role(id=1, name="Owner"), Equipment(equipment_id=1, name="Camera",
                       category="camera", daily_rate=100, description="")])
        db.flush()
        db.add_all([User(id=1, username="tester", password_hash="test-only", role_id=1),
                    EquipmentUnit(unit_id=1, equipment_id=1, asset_tag="TEST-1",
                                  unit_status="maintenance", maintenance_cycle=1,
                                  maintenance_started_at=NOW-timedelta(days=20))])
        db.commit()
    app = FastAPI()
    app.include_router(router)
    app.include_router(alerts_router)

    def session():
        with Session(engine) as db:
            yield db

    app.dependency_overrides[get_db] = session

    def client(role=UserRole.OWNER, permissions=(), active=True):
        identity = None if role is None else AuthenticatedUser(
            user_id=1, username="tester", role=role,
            permissions=frozenset(permissions), is_active=active)
        if identity is not None:
            with Session(engine) as db:
                db.get(User, 1).role_id = get_or_create_role(db, role.value).id
                db.commit()
        app.dependency_overrides[get_auth_provider] = lambda: Provider(identity)
        return TestClient(app)

    yield client, engine
    engine.dispose()


@pytest.mark.security
@pytest.mark.parametrize("role,permissions,active,read,policy,record", [
    (None, (), True, 401, 401, 401),
    (UserRole.CUSTOMER, ("view_risks", "manage_risks"), True, 403, 403, 403),
    (UserRole.ADMIN, ("manage_risks",), True, 403, 403, 403),
    (UserRole.ADMIN, ("view_risks",), True, 200, 403, 403),
    (UserRole.ADMIN, ("view_risks", "manage_risks"), True, 200, 200, 403),
    (UserRole.ADMIN, ("view_risks", "manage_risks", "view_products_inventory", "update_equipment"),
     True, 200, 200, 200),
    (UserRole.OWNER, (), True, 200, 200, 200),
    (UserRole.OWNER, (), False, 403, 403, 403),
])
def test_permissions(setup, role, permissions, active, read, policy, record):
    client, engine = setup
    with client(role, permissions, active) as c:
        for path in (POLICY, RECORD, ASSESS, "/api/v1/equipment-maintenance-policies"):
            response = c.get(path)
            assert response.status_code == read
            assert response.headers["cache-control"] == "no-store"
        assert c.put(POLICY + "/camera", json={"calendar_days": 1, "usage_days": 1}).status_code == policy
        assert c.post(RECORD, json={"serviced_at": iso(NOW)}).status_code == record
        assert c.post("/api/v1/alerts/scan").status_code == policy
    with Session(engine) as db:
        assert len(db.scalars(select(MaintenancePolicy)).all()) == int(policy == 200)
        assert len(db.scalars(select(MaintenanceRecord)).all()) == int(record == 200)


def test_model_policies_include_unlisted_models(setup):
    client, engine = setup
    with Session(engine) as db:
        db.add_all([
            Equipment(name="Camera 2", category="camera", daily_rate=100, description=""),
            Equipment(name="Lens", category="lens", daily_rate=100, description="", is_listed=False),
        ])
        db.commit()
    with client(UserRole.ADMIN, ("view_risks",)) as c:
        response = c.get("/api/v1/equipment-maintenance-policies")
        assert response.status_code == 200
        assert [(row["name"], row["category"], row["policy"]) for row in response.json()] == [
            ("Camera", "camera", None), ("Camera 2", "camera", None), ("Lens", "lens", None),
        ]


@pytest.mark.contract
def test_unknown_baseline_and_record_replay(setup):
    client, engine = setup
    with client() as c:
        data = c.get(ASSESS).json()
        assert data["level"] is None and data["service_due"] is False
        assert data["calendar_days_since_service"] is None
        assert data["usage_days_since_service"] is None
        assert "category_thresholds" in data["missing"]
        assert c.get(POLICY).json() == []
        assert c.get(RECORD).json() == {"items": [], "next_cursor": None}
        assert c.put(POLICY + "/unknown", json={"calendar_days": 1, "usage_days": 1}).status_code == 404
        policy = c.put(POLICY + "/camera", json={"calendar_days": 10, "usage_days": 5}).json()
        assert policy["updated_by"] == 1
        body = {"serviced_at": iso(NOW-timedelta(days=10)), "notes": "done"}
        result = c.post(RECORD, json=body)
        assert result.status_code == 200
        assert result.json()["performed_by"] == 1
        assert c.post(RECORD, json=body).json() == result.json()
        assert c.post(RECORD, json={**body, "notes": "changed"}).status_code == 409
        data = c.get(ASSESS).json()
        assert data["calendar_days_since_service"] == 10
        assert data["usage_days_since_service"] == 0
        assert data["service_due"] is False  # strict greater-than
        assert data["level"] is None  # no inspection
        assert "recent_damage" in data["missing"]
        assert c.get("/api/v1/equipment-units/999/risk-assessment").status_code == 404
    with Session(engine) as db:
        unit = db.get(EquipmentUnit, 1)
        assert (unit.unit_status, unit.maintenance_cycle) == ("maintenance", 1)
        assert len(db.scalars(select(MaintenanceRecord)).all()) == 1


@pytest.mark.parametrize("body", [
    {"calendar_days": 0, "usage_days": 1},
    {"calendar_days": 1, "usage_days": 36501},
    {"calendar_days": True, "usage_days": 1},
    {"calendar_days": "1", "usage_days": 1},
    {"calendar_days": 1, "usage_days": 1, "updated_by": 1},
])
def test_strict_policy(setup, body):
    client, _ = setup
    with client() as c:
        assert c.put(POLICY + "/camera", json=body).status_code == 422


@pytest.mark.parametrize("body", [
    {"serviced_at": "2026-12-08T12:00:00"},
    {"serviced_at": 123},
    {"serviced_at": "1796731200"},
    {"serviced_at": iso(NOW + timedelta(seconds=1))},
    {"serviced_at": iso(NOW - timedelta(days=21))},
    {"serviced_at": iso(NOW), "performed_by": 99},
    {"serviced_at": iso(NOW), "notes": "x"*2001},
])
def test_invalid_service(setup, body):
    client, engine = setup
    with client() as c:
        assert c.post(RECORD, json=body).status_code == 422
    with Session(engine) as db:
        assert db.scalars(select(MaintenanceRecord)).all() == []


def add_rental(db, number, status, start, end, *, events=True):
    db.add(Booking(booking_id=number, booking_number=f"B{number}", user_id=1,
                   total_amount=100, status="confirmed"))
    db.flush()
    db.add(Rental(rental_id=number, booking_id=number, unit_id=1,
                  daily_rate_at_booking=100, start_at=NOW-timedelta(days=30),
                  end_at=NOW-timedelta(days=29), rental_days=1, rental_amount=100, status=status))
    db.flush()
    if events:
        db.add(RentalEvent(rental_id=number, event_type="checked_out", occurred_at=start))
        if end is not None:
            db.add(RentalEvent(rental_id=number, event_type="returned", occurred_at=end))
    db.commit()


def test_actual_usage_and_alert_dedup(setup):
    client, engine = setup
    with client() as c:
        assert c.put(POLICY + "/camera", json={"calendar_days": 15, "usage_days": 2}).status_code == 200
        assert c.post(RECORD, json={"serviced_at": iso(NOW-timedelta(days=10))}).status_code == 200
    with Session(engine) as db:
        # Overlapping actual intervals; clipped to baseline, not booked dates.
        add_rental(db, 1, "returned", NOW-timedelta(days=9), NOW-timedelta(days=7))
        add_rental(db, 2, "returned", NOW-timedelta(days=8), NOW-timedelta(days=6))
        add_rental(db, 3, "confirmed", None, None, events=False)
        db.add(Inspection(unit_id=1, inspector_id=1, inspected_at=NOW-timedelta(days=2),
                          inspection_result="passed", damage_level=0))
        db.commit()
        value = assessment(db, 1)
        assert value.usage_days_since_service == 3
        assert value.level == "high"  # current maintenance status
        assert value.service_due
        assert "usage_threshold_exceeded" in value.reasons
        db.rollback()
        assert scan_risks(db)["service_due_created"] == 1
        alert = db.scalar(select(Alert).where(Alert.alert_type == "service_due"))
        alert.status = "resolved"
        db.commit()
        assert scan_risks(db)["service_due_created"] == 0
        # Missing history becomes unknown, not zero.
        add_rental(db, 4, "returned", None, None, events=False)
        value = assessment(db, 1)
        assert value.usage_days_since_service is None and value.level is None
        db.rollback()
        # A known calendar overrun is still reportable even if usage unknown.
        db.get(MaintenancePolicy, "camera").calendar_days = 1
        db.commit()
        assert scan_risks(db)["service_due_created"] == 0
    with client() as c:
        assert c.post(RECORD, json={"serviced_at": iso(NOW)}).status_code == 200
        assert c.get(RECORD+"?limit=1").json()["next_cursor"] is not None
    with Session(engine) as db:
        assert scan_risks(db)["service_due_created"] == 0
        db.get(EquipmentUnit, 1).unit_status = "retired"
        db.commit()
        assert scan_risks(db)["service_due_created"] == 0


def test_active_rental_blocks_service(setup):
    client, engine = setup
    with Session(engine) as db:
        add_rental(db, 1, "checked_out", NOW-timedelta(days=1), None)
    with client() as c:
        assert c.post(RECORD, json={"serviced_at": iso(NOW)}).status_code == 409
    with Session(engine) as db:
        assert db.scalars(select(MaintenanceRecord)).all() == []


def test_migration_preserves_old_data_and_guards_downgrade(tmp_path):
    url = f"sqlite:///{tmp_path / 'migration.db'}"
    env = dict(os.environ, DATABASE_URL=url)
    subprocess.run(["alembic", "upgrade", "0005_maintenance_cycle"], env=env, check=True)
    engine = make_engine(url)
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO equipment (equipment_id,name,category,daily_rate,description) VALUES (1,'camera','camera',10,'')"))
        conn.execute(text("INSERT INTO equipment_units (unit_id,equipment_id,asset_tag) VALUES (1,1,'TEST')"))
    subprocess.run(["alembic", "upgrade", "head"], env=env, check=True)
    subprocess.run(["alembic", "check"], env=env, check=True)
    with engine.begin() as conn:
        assert conn.scalar(text("SELECT COUNT(*) FROM equipment_units")) == 1
        assert conn.scalar(text("SELECT COUNT(*) FROM maintenance_records")) == 0
        assert conn.scalar(text("SELECT COUNT(*) FROM maintenance_policies")) == 0
        conn.execute(text("INSERT INTO roles (id,name) VALUES (1,'Owner')"))
        conn.execute(text("INSERT INTO users (id,username,role_id) VALUES (1,'tester',1)"))
        conn.execute(text("INSERT INTO maintenance_records (unit_id,performed_by,serviced_at) VALUES (1,1,'2026-01-01')"))
    result = subprocess.run(["alembic", "downgrade", "0005_maintenance_cycle"], env=env, capture_output=True)
    assert result.returncode != 0 and b"maintenance history or policies exist" in result.stderr
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT COUNT(*) FROM maintenance_records")) == 1
        assert conn.exec_driver_sql("PRAGMA foreign_key_check").fetchall() == []
        assert conn.exec_driver_sql("PRAGMA integrity_check").scalar() == "ok"
    engine.dispose()


def test_new_service_starts_new_alert_period(setup, monkeypatch):
    client, engine = setup
    with client() as c:
        assert c.put(POLICY + "/camera", json={"calendar_days": 1, "usage_days": 1}).status_code == 200
        assert c.post(RECORD, json={"serviced_at": iso(NOW-timedelta(days=10))}).status_code == 200
        # Calendar is known even without inspection data.
        assert c.get(ASSESS).json()["level"] is None
        assert c.get(ASSESS).json()["service_due"] is True
        assert c.post("/api/v1/alerts/scan").json()["service_due_created"] == 1
        assert c.post(RECORD, json={"serviced_at": iso(NOW)}).status_code == 200
        assert c.post("/api/v1/alerts/scan").json()["service_due_created"] == 0
        monkeypatch.setattr(availability_service, "utc_now", lambda: NOW+timedelta(days=2))
        assert c.post("/api/v1/alerts/scan").json()["service_due_created"] == 1
        assert c.post("/api/v1/alerts/scan").json()["service_due_created"] == 0
    with Session(engine) as db:
        assert len(db.scalars(select(Alert).where(Alert.alert_type == "service_due")).all()) == 2


@pytest.mark.parametrize("status", ["available", "retired"])
def test_record_does_not_change_nonmaintenance_units(setup, status):
    client, engine = setup
    with Session(engine) as db:
        db.get(EquipmentUnit, 1).unit_status = status
        db.commit()
    with client() as c:
        assert c.post(RECORD, json={"serviced_at": iso(NOW)}).status_code == 409


@pytest.mark.contract
def test_read_metadata_and_server_time(setup, monkeypatch):
    client, engine = setup
    with client(UserRole.ADMIN, ("view_risks",)) as c:
        first = c.get(ASSESS)
        assert first.status_code == 200
        data = first.json()
        assert data["maintenance_cycle"] == 1
        assert datetime.fromisoformat(data["maintenance_started_at"]) == (NOW - timedelta(days=20)).replace(tzinfo=timezone.utc)
        assert datetime.fromisoformat(data["as_of"]) == NOW.replace(tzinfo=timezone.utc)
        monkeypatch.setattr(availability_service, "utc_now", lambda: NOW + timedelta(seconds=10))
        assert datetime.fromisoformat(c.get(ASSESS).json()["as_of"]) == (NOW + timedelta(seconds=10)).replace(tzinfo=timezone.utc)
        assert c.post(RECORD, json={"serviced_at": iso(NOW)}).status_code == 403
    with Session(engine) as db:
        unit = db.get(EquipmentUnit, 1)
        unit.unit_status = "available"
        unit.maintenance_started_at = None
        db.commit()
    with client() as c:
        data = c.get(ASSESS).json()
        assert data["maintenance_cycle"] == 1
        assert data["maintenance_started_at"] is None


def test_model_policies_are_independent_and_drive_service_due_alerts(setup):
    client, engine = setup
    path = "/api/v1/equipment-maintenance-policies"
    with Session(engine) as db:
        db.add(Equipment(equipment_id=2, name="Camera B", category="camera", daily_rate=100, description=""))
        db.flush()
        db.add_all([
            EquipmentUnit(unit_id=2, equipment_id=2, asset_tag="TEST-2"),
            EquipmentUnit(unit_id=3, equipment_id=1, asset_tag="TEST-3"),
        ])
        db.flush()
        db.add_all(MaintenanceRecord(unit_id=unit_id, performed_by=1, serviced_at=NOW-timedelta(days=10))
                   for unit_id in (1, 2, 3))
        db.commit()

    with client() as c:
        assert c.put(path + "/1", json={"calendar_days": 5, "usage_days": 30}).status_code == 200
        assert c.put(path + "/2", json={"calendar_days": 20, "usage_days": 30}).status_code == 200
        assert c.put(path + "/999", json={"calendar_days": 1, "usage_days": 1}).status_code == 404
        assert [(row["equipment_id"], row["policy"]["calendar_days"]) for row in c.get(path).json()] == [(1, 5), (2, 20)]
        for unit_id, due in [(1, True), (2, False), (3, True)]:
            assessment_url = f"/api/v1/equipment-units/{unit_id}/risk-assessment"
            assert c.get(assessment_url).json()["service_due"] is due
        assert c.post("/api/v1/alerts/scan").json()["service_due_created"] == 2

    with client(UserRole.ADMIN, ("view_risks",)) as c:
        assert c.put(path + "/1", json={"calendar_days": 1, "usage_days": 1}).status_code == 403


def test_delete_model_policy_stops_reminders_and_keeps_alerts(setup):
    client, engine = setup
    path = "/api/v1/equipment-maintenance-policies"
    with Session(engine) as db:
        db.add(MaintenanceRecord(unit_id=1, performed_by=1, serviced_at=NOW-timedelta(days=10)))
        db.commit()
    with client() as c:
        c.put(path + "/1", json={"calendar_days": 5, "usage_days": 30})
        assert c.post("/api/v1/alerts/scan").json()["service_due_created"] == 1
    with client(UserRole.ADMIN, ("view_risks",)) as c:
        assert c.delete(path + "/1").status_code == 403
        assert c.get(path).json()[0]["policy"]["calendar_days"] == 5
    with client() as c:
        for _ in range(2):  # repeating the request is harmless
            response = c.delete(path + "/1")
            assert (response.status_code, response.json()["policy"]) == (200, None)
        assert c.delete(path + "/999").status_code == 404
        assert c.get(path).json()[0]["policy"] is None
        data = c.get(ASSESS).json()
        assert (data["policy"], data["service_due"]) == (None, False)
        assert c.get("/api/v1/alerts", params={"alert_type": "service_due"}).json()["items"][0]["status"] == "open"


def test_level_drops_only_after_service_and_reinspection(setup):
    _, engine = setup

    def inspect(db, when, damage):
        db.add(Inspection(unit_id=1, inspected_at=when, damage_level=damage, inspector_id=1,
                          inspection_result="failed" if damage >= 2 else "passed", maintenance_cycle=1))
        db.commit()
        return assessment(db, 1, NOW)

    def service(db, when):
        db.add(MaintenanceRecord(unit_id=1, performed_by=1, serviced_at=when))
        db.commit()
        return assessment(db, 1, NOW)

    with Session(engine) as db:
        db.add(EquipmentMaintenancePolicy(equipment_id=1, calendar_days=30, usage_days=30,
                                          updated_by=1, updated_at=NOW))
        db.get(EquipmentUnit, 1).unit_status = "available"
        service(db, NOW - timedelta(days=10))
        assert inspect(db, NOW - timedelta(days=9), 3).level == "high"
        # A passing inspection without another service does not clear the damage.
        assert inspect(db, NOW - timedelta(days=8), 0).level == "high"
        # A service without a later inspection does not clear it either.
        assert service(db, NOW - timedelta(days=7)).level == "high"
        repaired = inspect(db, NOW - timedelta(days=7), 0)
        assert (repaired.level, repaired.reasons, repaired.recent_damage) == ("low", (), 0)
        assert repaired.historical_max_damage == 3  # history stays visible
        assert inspect(db, NOW - timedelta(days=6), 1).level == "medium"
        assert inspect(db, NOW - timedelta(days=5), 2).level == "high"


def test_alerts_filter_by_unit(setup):
    client, engine = setup
    with Session(engine) as db:
        db.add(EquipmentUnit(unit_id=2, equipment_id=1, asset_tag="TEST-2"))
        db.flush()
        db.add_all([Alert(unit_id=unit, alert_type="damage", severity="high", status=status, message="x")
                    for unit, status in ((1, "open"), (2, "open"), (1, "resolved"), (1, "investigating"))])
        db.commit()
    with client() as c:
        page = c.get("/api/v1/alerts", params={"unit_id": 1, "unresolved": True}).json()
        assert page["total"] == 2
        assert [(row["unit_id"], row["status"]) for row in page["items"]] == [(1, "investigating"), (1, "open")]
        assert len(c.get("/api/v1/alerts", params={"unit_id": 1}).json()["items"]) == 3
        assert c.get("/api/v1/alerts", params={"unit_id": 0}).status_code == 422
