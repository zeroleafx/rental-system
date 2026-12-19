"""Only temporary SQLite fixtures. No real accounts, tokens, or project data."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import pytest
from fastapi import FastAPI, HTTPException, Header
from fastapi.testclient import TestClient
from sqlalchemy import Table, Column, Integer, String, DateTime, MetaData, select, event
from sqlalchemy.orm import Session, registry
from sqlalchemy.exc import IntegrityError
from app.database import make_engine
from risk_reference.models import Alert, Inspection
from app.services.risk_rules import (
    is_overdue,
    RiskInput,
    MaintenanceThresholds,
    assess_risk,
)
from risk_reference.service import (
    AlertPolicy,
    scan_overdue,
    record_overlap,
    record_service_risk,
)
from risk_reference.router import create_risks_router

NOW = datetime(2026, 11, 26, 12, tzinfo=timezone.utc)
POLICY = AlertPolicy(
    False,
    {2: "medium", 3: "high"},
    "medium",
    "medium",
    "medium",
    {
        "open": frozenset({"investigating", "resolved"}),
        "investigating": frozenset({"resolved"}),
        "resolved": frozenset(),
    },
    100,
)
THRESHOLDS = {"camera": MaintenanceThresholds(90, 30)}


@pytest.fixture
def env(tmp_path, monkeypatch):
    # Copy only candidate tables into an independent metadata, never mutate Base.
    metadata = MetaData()
    units = Table(
        "equipment_units", metadata, Column("unit_id", Integer, primary_key=True)
    )
    rentals = Table(
        "rentals",
        metadata,
        Column("rental_id", Integer, primary_key=True),
        Column("unit_id", Integer, nullable=False),
        Column("end_at", DateTime, nullable=False),
        Column("status", String, nullable=False),
    )
    # Map copies, so ORM flush can resolve foreign keys without touching shared Base.
    from risk_reference import service as risk_service
    import sys

    mapper_registry = registry(metadata=metadata)
    for original in (Inspection, Alert):
        clone = type(original.__name__, (), {})
        mapper_registry.map_imperatively(
            clone, original.__table__.to_metadata(metadata)
        )
        monkeypatch.setattr(risk_service, original.__name__, clone)
        monkeypatch.setattr(sys.modules[__name__], original.__name__, clone)
    engine = make_engine(f"sqlite:///{tmp_path}/test.db")
    try:
        metadata.create_all(engine)
        with engine.begin() as c:
            c.execute(units.insert(), [{"unit_id": 1}, {"unit_id": 2}])
            c.execute(
                rentals.insert(),
                [
                    {
                        "rental_id": 1,
                        "unit_id": 1,
                        "end_at": (NOW - timedelta(hours=1)).replace(tzinfo=None),
                        "status": "checked_out",
                    }
                ],
            )

        def get_test_db():
            with Session(engine) as db:
                yield db

        # Test-only dependency; no such bypass in application code.
        def test_admin(x_test_role: str | None = Header(default=None)):
            if x_test_role is None:
                raise HTTPException(401)
            if x_test_role != "admin":
                raise HTTPException(403)

        app = FastAPI()
        app.include_router(
            create_risks_router(
                require_admin=test_admin, policy=POLICY, db_dependency=get_test_db
            )
        )
        with TestClient(
            app,
            headers={
                "X-Test-Role": "admin",
                "X-Auth-Request": "1",
                "Idempotency-Key": "12345678-1234-4234-8234-123456789abc",
            },
        ) as client:
            yield SimpleNamespace(
                engine=engine, client=client, units=units, rentals=rentals
            )
    finally:
        engine.dispose()
        mapper_registry.dispose()


def payload(**kwargs):
    return (
        dict(
            unit_id=1,
            rental_id=1,
            inspected_at=NOW.isoformat(),
            damage_level=2,
            notes="測試",
            usage_days_since_service=4,
        )
        | kwargs
    )


@pytest.mark.parametrize(
    "offset,status,expected",
    [
        (1, "checked_out", False),
        (-1, "checked_out", True),
        (0, "checked_out", False),
        (-1, "returned", False),
        (-1, "canceled", False),
        (-1, "confirmed", False),
    ],
    ids=["T01", "T02", "T03", "T04", "T05", "confirmed"],
)
def test_overdue_rule(offset, status, expected):
    assert (
        is_overdue(status=status, end_at=NOW + timedelta(hours=offset), now=NOW)
        is expected
    )


@pytest.mark.parametrize(
    "level,expected",
    [(0, 0), (1, 0), (2, 1), (3, 1)],
    ids=["T06", "T07_provisional", "T08", "T09"],
)
def test_damage(env, level, expected):
    response = env.client.post("/api/v1/inspections", json=payload(damage_level=level))
    assert response.status_code == 201
    assert response.json()["inspected_at"].endswith("Z") or response.json()[
        "inspected_at"
    ].endswith("+00:00")
    with Session(env.engine) as db:
        alerts = list(db.scalars(select(Alert)))
        assert len(alerts) == expected
        if expected:
            assert alerts[0].alert_type == "damage" and "人工檢查" in alerts[0].message
        assert (
            db.get(Inspection, response.json()["inspection_id"]).damage_level == level
        )
        assert db.execute(select(env.rentals.c.status)).scalar_one() == "checked_out"


@pytest.mark.parametrize(
    "changes,code",
    [
        ({"damage_level": -1}, 422),
        ({"damage_level": 4}, 422),
        ({"usage_days_since_service": -1}, 422),
        ({"unit_id": 99}, 404),
        ({"rental_id": 99}, 404),
        ({"unit_id": 2}, 400),
        ({"damage_level": True}, 422),
        ({"damage_level": 1.0}, 422),
        ({"inspected_at": "2026-11-26T12:00:00"}, 422),
        ({"status": "maintenance"}, 422),
    ],
    ids=[
        "T10",
        "T11",
        "T12",
        "T13",
        "T14",
        "T15",
        "bool",
        "float",
        "naive_time",
        "extra",
    ],
)
def test_invalid_inspection(env, changes, code):
    r = env.client.post("/api/v1/inspections", json=payload(**changes))
    assert r.status_code == code
    assert set(r.json()) == {"error_code", "message", "details"}
    with Session(env.engine) as db:
        assert not list(db.scalars(select(Inspection))) and not list(
            db.scalars(select(Alert))
        )


def test_t18_scan_twice(env):
    with Session(env.engine) as db:
        first = scan_overdue(db, NOW, POLICY)
        assert len(first) == 1 and first[0].alert_type == "overdue"
        db.commit()
        assert scan_overdue(db, NOW, POLICY) == []


@pytest.mark.parametrize("rid", [1, None], ids=["T19", "T20"])
def test_overlap(env, rid):
    with Session(env.engine) as db:
        alert = record_overlap(
            db, unit_id=1, rental_id=rid, event_key="event_1", now=NOW, policy=POLICY
        )
        aid = alert.alert_id
        db.commit()
        assert (
            record_overlap(
                db,
                unit_id=1,
                rental_id=rid,
                event_key="event_1",
                now=NOW,
                policy=POLICY,
            ).alert_id
            == aid
        )
        assert (
            record_overlap(
                db,
                unit_id=1,
                rental_id=rid,
                event_key="event_2",
                now=NOW,
                policy=POLICY,
            ).alert_id
            != aid
        )
        assert alert.alert_type == "overlap" and alert.rental_id == rid


def test_t16_service_due(env):
    with Session(env.engine) as db:
        kwargs = dict(
            unit_id=1,
            service_cycle_key="cycle_1",
            data=RiskInput("camera", 91, 20, 0, 0, "available"),
            thresholds=THRESHOLDS,
            now=NOW,
            policy=POLICY,
        )
        assert record_service_risk(db, **kwargs).service_due
        db.commit()
        record_service_risk(db, **kwargs)
        rows = list(db.scalars(select(Alert)))
        assert len(rows) == 1 and rows[0].alert_type == "service_due"


def test_t17_missing():
    result = assess_risk(RiskInput("camera", None, 0, 0, 0, "available"), THRESHOLDS)
    assert result.level is None and "calendar_days_since_service" in result.missing


def test_t30_risk_threshold():
    result = assess_risk(RiskInput("camera", 90, 31, 0, 0, "available"), THRESHOLDS)
    assert result.level == "medium" and result.reasons == ("usage_threshold_exceeded",)
    assert (
        assess_risk(RiskInput("camera", 90, 30, 0, 0, "available"), THRESHOLDS).level
        == "low"
    )
    assert (
        assess_risk(RiskInput("camera", 1, 1, 2, 2, "available"), THRESHOLDS).level
        == "high"
    )


def test_t21_t22_alert_list_patch(env):
    assert env.client.post("/api/v1/inspections", json=payload()).status_code == 201
    r = env.client.get("/api/v1/alerts")
    assert r.status_code == 200
    item = r.json()[0]
    assert item["status"] == "open" and item["alert_type"] == "damage"
    r = env.client.patch(
        f"/api/v1/alerts/{item['alert_id']}", json={"status": "investigating"}
    )
    assert r.status_code == 200 and r.json()["status"] == "investigating"
    r = env.client.patch(
        f"/api/v1/alerts/{item['alert_id']}", json={"status": "resolved"}
    )
    assert r.status_code == 200
    assert (
        env.client.patch(
            f"/api/v1/alerts/{item['alert_id']}", json={"status": "open"}
        ).status_code
        == 400
    )


def test_t23_t24_alert_errors(env):
    assert (
        env.client.patch("/api/v1/alerts/99", json={"status": "unknown"}).status_code
        == 422
    )
    assert (
        env.client.patch("/api/v1/alerts/99", json={"status": "resolved"}).status_code
        == 404
    )


@pytest.mark.parametrize(
    "role,code", [(None, 401), ("customer", 403)], ids=["T25_mock", "T26_mock"]
)
def test_auth(env, role, code):
    env.client.headers.clear()
    if role:
        env.client.headers["X-Test-Role"] = role
    assert env.client.get("/api/v1/alerts").status_code == code
    assert env.client.post("/api/v1/inspections", json=payload()).status_code == code
    assert (
        env.client.patch("/api/v1/alerts/1", json={"status": "resolved"}).status_code
        == code
    )


def test_t27_timezone():
    assert not is_overdue(
        status="checked_out",
        end_at=NOW.astimezone(timezone(timedelta(hours=8))),
        now=NOW,
    )


def test_t28_valid(env):
    r = env.client.post(
        "/api/v1/inspections", json=payload(rental_id=None, damage_level=0)
    )
    assert r.status_code == 201 and r.json()["rental_id"] is None


def test_t29_rollback(env):
    def fail_alert(mapper, conn, target):
        raise IntegrityError("test-only", {}, Exception("test failure"))

    event.listen(Alert, "before_insert", fail_alert)
    try:
        r = env.client.post("/api/v1/inspections", json=payload())
        assert r.status_code == 500 and r.json()["error_code"] == "database_error"
    finally:
        event.remove(Alert, "before_insert", fail_alert)
    with Session(env.engine) as db:
        assert not list(db.scalars(select(Inspection))) and not list(
            db.scalars(select(Alert))
        )
    assert env.client.post("/api/v1/inspections", json=payload()).status_code == 201


def test_current_schema_fails_closed(tmp_path):
    engine = make_engine(f"sqlite:///{tmp_path}/old.db")

    def db_dep():
        with Session(engine) as db:
            yield db

    def admin_test():
        return None

    app = FastAPI()
    app.include_router(
        create_risks_router(
            require_admin=admin_test, policy=POLICY, db_dependency=db_dep
        )
    )
    try:
        with TestClient(app) as c:
            r = c.get("/api/v1/alerts")
            assert (
                r.status_code == 503
                and r.json()["error_code"] == "risks_schema_unavailable"
            )
    finally:
        engine.dispose()


def test_upstream_equipment_coexists(tmp_path):
    from app.models import Equipment
    from app.routers import equipment
    from app.database import get_db

    engine = make_engine(f"sqlite:///{tmp_path}/catalog.db")
    Equipment.__table__.create(engine)
    try:
        with Session(engine) as db:
            db.add(
                Equipment(
                    equipment_id=1,
                    name="Camera",
                    category="camera",
                    daily_rate=100,
                    description="",
                    is_listed=True,
                )
            )
            db.commit()

        def db_dep():
            with Session(engine) as db:
                yield db

        def admin_test():
            return None

        app = FastAPI()
        app.include_router(equipment.router)
        app.include_router(
            create_risks_router(
                require_admin=admin_test, policy=POLICY, db_dependency=db_dep
            )
        )
        app.dependency_overrides[get_db] = db_dep
        with TestClient(app) as c:
            assert c.get("/api/v1/equipment").json()[0]["equipment_id"] == 1
            assert c.get("/api/v1/equipment/1").status_code == 200
            assert c.get("/api/v1/equipment/99").status_code == 404
            assert c.get("/api/v1/alerts").status_code == 503
            assert c.get("/api/v1/equipment/1").status_code == 200
    finally:
        engine.dispose()


def test_overdue_database_boundaries_and_batch(env):
    from risk_reference.service import serialized_alert_session

    with env.engine.begin() as c:
        c.execute(
            env.rentals.insert(),
            [
                dict(
                    rental_id=rid,
                    unit_id=1,
                    end_at=(NOW + timedelta(hours=offset)).replace(tzinfo=None),
                    status=status,
                )
                for rid, offset, status in [
                    (2, 0, "checked_out"),
                    (3, 1, "checked_out"),
                    (4, -1, "returned"),
                    (5, -1, "canceled"),
                    (6, -1, "checked_out"),
                ]
            ],
        )
    with serialized_alert_session(env.engine) as db:
        assert [a.rental_id for a in scan_overdue(db, NOW, POLICY, batch_size=1)] == [1]
    with serialized_alert_session(env.engine) as db:
        assert [a.rental_id for a in scan_overdue(db, NOW, POLICY, batch_size=1)] == [6]
    with serialized_alert_session(env.engine) as db:
        assert scan_overdue(db, NOW, POLICY) == []


def test_concurrent_dedup(env):
    from concurrent.futures import ThreadPoolExecutor
    from risk_reference.service import serialized_alert_session

    def worker():
        with serialized_alert_session(env.engine) as db:
            return record_overlap(
                db,
                unit_id=1,
                rental_id=None,
                event_key="same_event",
                now=NOW,
                policy=POLICY,
            ).alert_id

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert len(set(pool.map(lambda _: worker(), range(2)))) == 1
    with Session(env.engine) as db:
        assert len(list(db.scalars(select(Alert)))) == 1


@pytest.mark.parametrize(
    "value",
    ["1760000000", "0001-01-01T00:00:00+08:00", "9999-12-31T23:59:59-08:00"],
    ids=["epoch-string", "utc-underflow", "utc-overflow"],
)
def test_r04_strict_timestamp(env, value):
    with TestClient(
        env.client.app,
        headers={
            "X-Test-Role": "admin",
            "X-Auth-Request": "1",
            "Idempotency-Key": "12345678-1234-4234-8234-123456789abc",
        },
        raise_server_exceptions=False,
    ) as c:
        r = c.post("/api/v1/inspections", json=payload(inspected_at=value))
    assert r.status_code == 422
    with Session(env.engine) as db:
        assert not list(db.scalars(select(Inspection))) and not list(
            db.scalars(select(Alert))
        )


def test_r05_stale_status_update(env):
    from risk_reference.schemas import AlertUpdate
    from risk_reference.service import update_alert, RiskError

    assert env.client.post("/api/v1/inspections", json=payload()).status_code == 201
    with Session(env.engine) as stale:
        old = stale.get(Alert, 1)
        assert old.status == "open"
        assert (
            env.client.patch(
                "/api/v1/alerts/1", json={"status": "resolved"}
            ).status_code
            == 200
        )
        with pytest.raises(RiskError) as exc:
            update_alert(stale, 1, AlertUpdate(status="investigating"), POLICY)
        assert exc.value.status == 400 and exc.value.code == "invalid_status_transition"
        stale.rollback()
    assert env.client.get("/api/v1/alerts").json()[0]["status"] == "resolved"


def test_r06_sql_text_is_literal(env):
    text = "<script>alert(1)</script> ' OR 1=1 --"
    r = env.client.post("/api/v1/inspections", json=payload(notes=text))
    assert r.status_code == 201 and r.json()["notes"] == text
    with Session(env.engine) as db:
        assert db.get(Inspection, r.json()["inspection_id"]).notes == text
        assert len(list(db.scalars(select(Inspection)))) == 1


def test_r07_extra_patch_fields(env):
    assert env.client.post("/api/v1/inspections", json=payload()).status_code == 201
    assert (
        env.client.patch(
            "/api/v1/alerts/1",
            json={"status": "resolved", "severity": "low", "role": "admin"},
        ).status_code
        == 422
    )
    assert env.client.get("/api/v1/alerts").json()[0]["status"] == "open"


@pytest.mark.contract
def test_candidate_risk_openapi_contract(env):
    """Check the unmounted candidate router, even before main is integrated."""
    import re

    spec = env.client.app.openapi()
    # Same naming rule as main's test_api_conventions; headers are excluded.
    snake_case = re.compile(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)*")
    http_methods = {"get", "post", "put", "patch", "delete", "head", "options", "trace"}
    expected = {
        "/api/v1/alerts": ("get", set(), set(), "200", "AlertRead", None),
        "/api/v1/alerts/page": (
            "get",
            {"limit", "before_id", "alert_type", "status", "severity"},
            set(),
            "200",
            "AlertPage",
            None,
        ),
        "/api/v1/inspections": (
            "post",
            set(),
            set(),
            "201",
            "InspectionRead",
            "InspectionCreate",
        ),
        "/api/v1/alerts/{alert_id}": (
            "patch",
            set(),
            {"alert_id"},
            "200",
            "AlertRead",
            "AlertUpdate",
        ),
    }
    assert set(spec["paths"]) == set(expected)
    for path, (
        method,
        queries,
        path_fields,
        status,
        response_name,
        request_name,
    ) in expected.items():
        operations = spec["paths"][path]
        assert path.startswith("/api/v1/")
        assert set(re.findall(r"\{([^}]+)\}", path)) == path_fields
        assert set(operations) & http_methods == {method}
        operation = operations[method]
        parameters = operations.get("parameters", []) + operation.get("parameters", [])
        for location, fields in (("query", queries), ("path", path_fields)):
            names = {param["name"] for param in parameters if param["in"] == location}
            assert names == fields, (path, location)
            assert all(snake_case.fullmatch(name) for name in names)
        response = operation["responses"][status]["content"]["application/json"][
            "schema"
        ]
        if path == "/api/v1/alerts":
            assert response["type"] == "array"
            response = response["items"]
        assert response["$ref"] == f"#/components/schemas/{response_name}"
        if request_name is None:
            assert "requestBody" not in operation
        else:
            body = operation["requestBody"]["content"]["application/json"]["schema"]
            assert body["$ref"] == f"#/components/schemas/{request_name}"

    schemas = spec["components"]["schemas"]
    inspection_fields = {
        "unit_id",
        "rental_id",
        "inspected_at",
        "damage_level",
        "notes",
        "usage_days_since_service",
    }
    expected_fields = {
        "InspectionCreate": inspection_fields,
        "InspectionRead": inspection_fields | {"inspection_id"},
        "AlertRead": {
            "alert_id",
            "unit_id",
            "rental_id",
            "alert_type",
            "severity",
            "status",
            "message",
            "created_at",
        },
        "AlertPage": {"items", "next_before_id"},
        "AlertUpdate": {"status"},
    }
    for name, fields in expected_fields.items():
        assert set(schemas[name]["properties"]) == fields, name
    assert (
        schemas["AlertPage"]["properties"]["items"]["items"]["$ref"]
        == "#/components/schemas/AlertRead"
    )

    def check_schema_fields(node, location):
        # Match main's recursive schema-property check without importing its app.
        if isinstance(node, list):
            for index, value in enumerate(node):
                check_schema_fields(value, f"{location}[{index}]")
        elif isinstance(node, dict):
            for key, value in node.items():
                if key == "properties":
                    for field in value:
                        assert snake_case.fullmatch(field), f"{location}: {field}"
                if key not in {"example", "examples", "default", "enum"}:
                    check_schema_fields(value, f"{location}.{key}")

    check_schema_fields(spec["paths"], "paths")
    check_schema_fields(schemas, "schemas")


@pytest.mark.contract
@pytest.mark.parametrize("count", [0, 100, 101, 1001])
def test_cursor_pagination(env, count):
    with env.engine.begin() as conn:
        if count:
            conn.execute(
                Alert.__table__.insert(),
                [
                    dict(
                        alert_id=i,
                        unit_id=1,
                        rental_id=1,
                        alert_type="damage",
                        severity="medium",
                        status="resolved" if i % 2 else "open",
                        message="test",
                        created_at=NOW.replace(tzinfo=None),
                    )
                    for i in range(1, count + 1)
                ],
            )
    seen = []
    params = {"limit": 100}
    while True:
        response = env.client.get("/api/v1/alerts/page", params=params)
        assert response.status_code == 200
        page = response.json()
        assert len(page["items"]) <= 100
        seen.extend(row["alert_id"] for row in page["items"])
        if page["next_before_id"] is None:
            break
        params["before_id"] = page["next_before_id"]
    assert seen == list(range(count, 0, -1))
    assert env.client.get("/api/v1/alerts").status_code == (503 if count > 100 else 200)
    filtered = env.client.get(
        "/api/v1/alerts/page",
        params={"status": "resolved", "alert_type": "damage", "severity": "medium"},
    ).json()
    assert all(row["status"] == "resolved" for row in filtered["items"])
    assert (
        env.client.get("/api/v1/alerts/page", params={"limit": 101}).status_code == 422
    )
    assert (
        env.client.get("/api/v1/alerts/page", params={"before_id": 0}).status_code
        == 422
    )


@pytest.mark.contract
def test_idempotency_replay_and_conflict(env):
    first = env.client.post("/api/v1/inspections", json=payload())
    second = env.client.post(
        "/api/v1/inspections", json=payload(inspected_at="2026-11-26T20:00:00+08:00")
    )
    assert first.status_code == second.status_code == 201
    assert first.json() == second.json()
    assert (
        env.client.post(
            "/api/v1/inspections", json=payload(notes="different")
        ).status_code
        == 409
    )
    third = env.client.post(
        "/api/v1/inspections",
        json=payload(),
        headers={"Idempotency-Key": "12345678-1234-4234-8234-123456789abd"},
    )
    assert (
        third.status_code == 201
        and third.json()["inspection_id"] != first.json()["inspection_id"]
    )
    with Session(env.engine) as db:
        assert (
            len(list(db.scalars(select(Inspection))))
            == len(list(db.scalars(select(Alert))))
            == 2
        )


def test_concurrent_inspection_replay(env):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    barrier = Barrier(2)

    def worker():
        with TestClient(env.client.app, headers=dict(env.client.headers)) as client:
            barrier.wait(timeout=5)
            return client.post("/api/v1/inspections", json=payload())

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: worker(), range(2)))
    assert [r.status_code for r in responses] == [201, 201]
    assert responses[0].json() == responses[1].json()
    with Session(env.engine) as db:
        assert (
            len(list(db.scalars(select(Inspection))))
            == len(list(db.scalars(select(Alert))))
            == 1
        )


@pytest.mark.security
def test_write_header_key_and_page_permissions(env):
    with TestClient(env.client.app, headers={"X-Test-Role": "admin"}) as client:
        assert client.post("/api/v1/inspections", json=payload()).status_code == 403
        assert (
            client.patch("/api/v1/alerts/1", json={"status": "resolved"}).status_code
            == 403
        )
        assert (
            client.post(
                "/api/v1/inspections", json=payload(), headers={"X-Auth-Request": "1"}
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/v1/inspections",
                json=payload(),
                headers={"X-Auth-Request": "1", "Idempotency-Key": "invalid"},
            ).status_code
            == 422
        )
    for headers, expected in [({}, 401), ({"X-Test-Role": "customer"}, 403)]:
        with TestClient(env.client.app, headers=headers) as client:
            assert client.get("/api/v1/alerts/page").status_code == expected
    with Session(env.engine) as db:
        assert not list(db.scalars(select(Inspection)))


@pytest.mark.security
def test_main_cookie_auth_integration(env, monkeypatch):
    # Runs on an integration checkout containing main's real account module.
    # No test-role dependency on this router. Rental tables remain isolated candidates.
    from app.routers import auth_session as auth, equipment
    from app.auth.dependencies import require_permission
    from app.database import get_db
    from app.models import Role, User, AuthSession, Equipment, AdminPermission

    for model in (Role, User, AuthSession, Equipment, AdminPermission):
        model.__table__.create(env.engine)
    with Session(env.engine) as db:
        db.add(
            Equipment(
                equipment_id=42,
                name="Integration fixture",
                category="camera",
                daily_rate=100,
                description="Test only",
                is_listed=True,
            )
        )
        db.commit()
    monkeypatch.setenv("AUTH_SECURE_COOKIE", "false")
    monkeypatch.setenv("RENTAL_BROWSER_ORIGIN", "http://localhost:5173")

    def test_db():
        with Session(env.engine) as db:
            yield db

    app = FastAPI()
    app.dependency_overrides[get_db] = test_db
    app.include_router(auth.router)
    app.include_router(equipment.router)
    app.include_router(
        create_risks_router(
            require_admin=require_permission("manage_risks"),
            require_write_header=auth.require_local_write,
            policy=POLICY,
        )
    )
    headers = {
        "Origin": "http://localhost:5173",
        "X-Auth-Request": "1",
        "Idempotency-Key": "12345678-1234-4234-8234-123456789abc",
    }
    credentials = {
        "username": "risk_test_user",
        "email": "risk_test_user@example.com",
        "password": "example-test-123",
    }
    customer = {
        "username": "risk_test_customer",
        "email": "risk_test_customer@example.com",
        "password": "customer-demo-12",
    }

    def assert_denied(client, status, alert_id=1):
        requests = [
            ("GET", "/api/v1/alerts", {}),
            ("GET", "/api/v1/alerts/page", {}),
            ("POST", "/api/v1/inspections", {"json": payload(), "headers": headers}),
            (
                "PATCH",
                f"/api/v1/alerts/{alert_id}",
                {"json": {"status": "resolved"}, "headers": headers},
            ),
        ]
        for method, path, options in requests:
            response = client.request(method, path, **options)
            assert response.status_code == status, (method, path, response.status_code)
            assert response.json()["error_code"] == (
                "unauthenticated" if status == 401 else "forbidden"
            )
            assert set(response.json()) == {"error_code", "message", "details"}
            assert response.headers["cache-control"] == "no-store"

    def assert_counts(inspections, alerts, status=None):
        with Session(env.engine) as db:
            assert len(list(db.scalars(select(Inspection)))) == inspections
            rows = list(db.scalars(select(Alert)))
            assert len(rows) == alerts
            if status is not None:
                assert rows[0].status == status
            assert (
                db.execute(select(env.rentals.c.status)).scalar_one() == "checked_out"
            )

    with TestClient(app) as client:
        public = client.get("/api/v1/equipment")
        assert public.status_code == 200
        assert public.json() == [client.get("/api/v1/equipment/42").json()]
        assert public.json()[0]["equipment_id"] == 42
        assert_denied(client, 401)
        assert_counts(0, 0)
        for account in (credentials, customer):
            assert (
                client.post(
                    "/api/v1/auth/register", json=account, headers=headers
                ).status_code
                == 201
            )
        assert (
            client.post(
                "/api/v1/auth/login", json=customer, headers=headers
            ).status_code
            == 200
        )
        assert_denied(client, 403)
        assert_counts(0, 0)
        assert client.post("/api/v1/auth/logout", headers=headers).status_code == 204
        # Provision only the isolated test admin; no public role API or default account.
        with Session(env.engine) as db:
            role = Role(name="admin")
            db.add(role)
            db.flush()
            user = db.scalar(
                select(User).where(User.username == credentials["username"])
            )
            user.role_id = role.id
            db.add_all(
                [
                    AdminPermission(user_id=user.id, permission_key=permission)
                    for permission in ("view_risks", "manage_risks")
                ]
            )
            db.commit()
        login = client.post("/api/v1/auth/login", json=credentials, headers=headers)
        assert login.status_code == 200 and "HttpOnly" in login.headers["set-cookie"]
        assert "SameSite=strict" in login.headers["set-cookie"]
        assert login.json()["role"] == "admin"
        assert set(login.json()) == {"user_id", "username", "email", "role"}
        token = client.cookies["rental_session"]
        assert client.get("/api/v1/auth/me").json() == {
            "username": credentials["username"],
            "email": credentials["email"],
            "role": "Admin",
            "permissions": ["manage_risks", "view_risks"],
        }
        assert client.get("/api/v1/alerts").json() == []
        assert client.get("/api/v1/alerts/page").json() == {
            "items": [],
            "next_before_id": None,
        }
        # Supply a valid idempotency key even when omitting the CSRF header.
        no_csrf = {"Idempotency-Key": headers["Idempotency-Key"]}
        assert (
            client.post(
                "/api/v1/inspections", json=payload(), headers=no_csrf
            ).status_code
            == 403
        )
        assert_counts(0, 0)
        created = client.post("/api/v1/inspections", json=payload(), headers=headers)
        assert created.status_code == 201
        replay = client.post("/api/v1/inspections", json=payload(), headers=headers)
        assert replay.status_code == 201 and replay.json() == created.json()
        assert_counts(1, 1, "open")
        listing = client.get("/api/v1/alerts")
        page = client.get("/api/v1/alerts/page")
        assert listing.status_code == page.status_code == 200
        assert listing.json() == page.json()["items"]
        alert_id = listing.json()[0]["alert_id"]
        path = f"/api/v1/alerts/{alert_id}"
        assert client.patch(path, json={"status": "resolved"}).status_code == 403
        assert_counts(1, 1, "open")
        assert (
            client.patch(path, json={"status": "resolved"}, headers=headers).status_code
            == 200
        )
        assert_counts(1, 1, "resolved")
        assert client.post("/api/v1/auth/logout", headers=headers).status_code == 204
        client.cookies.clear()
        assert_denied(client, 401, alert_id)
        # A previously valid cookie is rejected by the real server after revocation.
        client.cookies.set("rental_session", token)
        assert_denied(client, 401, alert_id)
        client.cookies.clear()
        assert (
            client.post(
                "/api/v1/auth/login", json=customer, headers=headers
            ).status_code
            == 200
        )
        assert_denied(client, 403, alert_id)
        assert_counts(1, 1, "resolved")
        assert client.get("/api/v1/equipment").json() == public.json()
        assert client.get("/api/v1/equipment/42").json() == public.json()[0]


@pytest.mark.parametrize(
    "variant",
    [
        "missing_table",
        "missing_column",
        "no_unique",
        "ordinary_index",
        "partial_unique",
        "composite_unique",
        "expression_unique",
        "unique_index",
    ],
)
def test_round2_actual_inspection_key_schema(env, variant):
    """Reject incomplete schema before INSERT, including misleading indexes."""
    from risk_reference.service import RiskError, require_schema

    with env.engine.begin() as conn:
        conn.exec_driver_sql("ALTER TABLE inspections RENAME TO old_inspections")
        if variant != "missing_table":
            columns = "inspection_id,unit_id,rental_id,inspected_at,damage_level,notes,usage_days_since_service"
            if variant != "missing_column":
                columns += ",request_key"
            conn.exec_driver_sql(
                f"CREATE TABLE inspections AS SELECT {columns} FROM old_inspections WHERE 0"
            )
        conn.exec_driver_sql("DROP TABLE old_inspections")
        ddl = {
            "ordinary_index": "CREATE INDEX candidate_key ON inspections(request_key)",
            "partial_unique": "CREATE UNIQUE INDEX candidate_key ON inspections(request_key) WHERE request_key IS NOT NULL",
            "composite_unique": "CREATE UNIQUE INDEX candidate_key ON inspections(request_key,unit_id)",
            "expression_unique": "CREATE UNIQUE INDEX candidate_key ON inspections(lower(request_key))",
            "unique_index": "CREATE UNIQUE INDEX candidate_key ON inspections(request_key)",
        }.get(variant)
        if ddl:
            conn.exec_driver_sql(ddl)
    with Session(env.engine) as db:
        if variant == "unique_index":
            require_schema(db, "equipment_units", "rentals", "inspections", "alerts")
        else:
            with pytest.raises(RiskError) as exc:
                require_schema(
                    db, "equipment_units", "rentals", "inspections", "alerts"
                )
            assert (exc.value.status, exc.value.code) == (
                503,
                "risks_schema_unavailable",
            )
    if variant != "unique_index":
        result = env.client.post("/api/v1/inspections", json=payload())
        assert result.status_code == 503
        assert result.json()["error_code"] == "risks_schema_unavailable"
        with env.engine.connect() as conn:
            assert conn.exec_driver_sql("SELECT count(*) FROM alerts").scalar() == 0
            if variant != "missing_table":
                assert (
                    conn.exec_driver_sql("SELECT count(*) FROM inspections").scalar()
                    == 0
                )


def test_round2_unique_index_supports_real_replay(env):
    """An independent full unique index is an equivalent conflict target."""
    with env.engine.begin() as conn:
        conn.exec_driver_sql("DROP TABLE inspections")
        conn.exec_driver_sql("""CREATE TABLE inspections (
            inspection_id INTEGER PRIMARY KEY, request_key VARCHAR(36), unit_id INTEGER NOT NULL,
            rental_id INTEGER, inspected_at DATETIME NOT NULL, damage_level INTEGER NOT NULL,
            notes TEXT NOT NULL, usage_days_since_service INTEGER NOT NULL)""")
        conn.exec_driver_sql(
            "CREATE UNIQUE INDEX candidate_key ON inspections(request_key)"
        )
    first = env.client.post("/api/v1/inspections", json=payload())
    second = env.client.post("/api/v1/inspections", json=payload())
    assert first.status_code == second.status_code == 201
    assert first.json() == second.json()
    with Session(env.engine) as db:
        assert len(list(db.scalars(select(Inspection)))) == 1
        assert len(list(db.scalars(select(Alert)))) == 1


def test_round2_database_failure_not_misclassified(env):
    from sqlalchemy.exc import OperationalError

    def fail_catalog(conn, cursor, statement, parameters, context, executemany):
        if "pragma_index_list" in statement:
            raise OperationalError(
                statement, parameters, Exception("database unavailable")
            )

    event.listen(env.engine, "before_cursor_execute", fail_catalog)
    try:
        result = env.client.post("/api/v1/inspections", json=payload())
        assert result.status_code == 500
        assert result.json()["error_code"] == "database_error"
    finally:
        event.remove(env.engine, "before_cursor_execute", fail_catalog)


@pytest.mark.contract
def test_round2_pending_integer_contract(env):
    """Document the current backend range; R10 requires team approval to align JS."""
    safe = 2**53 - 1
    unsafe = 2**53
    with env.engine.begin() as conn:
        conn.execute(env.units.insert(), [{"unit_id": safe}, {"unit_id": unsafe}])
        conn.execute(
            Alert.__table__.insert(),
            [
                dict(
                    alert_id=n,
                    unit_id=1,
                    rental_id=1,
                    alert_type="damage",
                    severity="medium",
                    status="open",
                    message="boundary",
                    created_at=NOW.replace(tzinfo=None),
                )
                for n in (safe, unsafe)
            ],
        )
    first = env.client.get("/api/v1/alerts/page", params={"limit": 1}).json()
    assert first["items"][0]["alert_id"] == first["next_before_id"] == unsafe
    assert (
        env.client.get("/api/v1/alerts/page", params={"before_id": unsafe}).json()[
            "items"
        ][0]["alert_id"]
        == safe
    )
    for n in (safe, unsafe):
        assert (
            env.client.patch(
                f"/api/v1/alerts/{n}", json={"status": "resolved"}
            ).status_code
            == 200
        )
        r = env.client.post(
            "/api/v1/inspections",
            json=payload(
                unit_id=n, rental_id=None, usage_days_since_service=n, damage_level=0
            ),
            headers={
                "Idempotency-Key": f"12345678-1234-4234-8234-123456789ab{int(n == unsafe)}"
            },
        )
        assert (
            r.status_code == 201
            and r.json()["unit_id"] == r.json()["usage_days_since_service"] == n
        )
    for n in (0, -1, 2**63):
        assert (
            env.client.get("/api/v1/alerts/page", params={"before_id": n}).status_code
            == 422
        )
        assert (
            env.client.patch(
                f"/api/v1/alerts/{n}", json={"status": "resolved"}
            ).status_code
            == 422
        )
        assert (
            env.client.post("/api/v1/inspections", json=payload(unit_id=n)).status_code
            == 422
        )
