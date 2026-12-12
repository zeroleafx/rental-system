
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from uuid import NAMESPACE_URL, uuid4, uuid5

import pytest

from pydantic import ValidationError
from sqlalchemy import select, func
from sqlalchemy.orm import Session

from app.auth.schemas import AuthenticatedUser, UserRole
from app.database import Base, make_engine

from app.models import (
    Equipment,
    EquipmentUnit,
    Inspection,
    Booking,
    Rental,
    Role,
    User,
)

from app.schemas.inspection import InspectionCreate

from app.services import availability_service
from app.services import inspection_service

from app.services.inspection_service import (
    InspectionServiceError,
    create_inspection,
    list_inspections,
    get_latest_inspection,
)


NOW = datetime(2030, 1, 10, 2, 0)

START = datetime(2030, 1, 8, 2, 0)

END = datetime(2030, 1, 10, 2, 0)


# 測試資料庫
@pytest.fixture
def engine(tmp_path, monkeypatch):

    engine = make_engine(
        f"sqlite:///{tmp_path / 'inspection_test.db'}"
    )

    Base.metadata.create_all(engine)

    monkeypatch.setattr(
        availability_service,
        "utc_now",
        lambda: NOW,
    )

    with Session(engine) as db:

        role = Role(
            name="Customer",
        )

        db.add(role)
        db.flush()

        customer = User(
            external_user_id="customer-001",
            username="customer001",
            password_hash=None,
            role_id=role.id,
            is_active=True,
        )

        equipment = Equipment(
            equipment_id=1,
            name="Camera A",
            category="Camera",
            daily_rate=600,
            description="Inspection test camera",
            is_listed=True,
        )

        db.add_all([
            customer,
            equipment,
        ])

        db.flush()

        db.add_all([
            EquipmentUnit(
                unit_id=1,
                equipment_id=1,
                asset_tag="CAM-001",
                unit_status="maintenance",
                maintenance_cycle=1,
                maintenance_started_at=NOW,
            ),
            EquipmentUnit(
                unit_id=2,
                equipment_id=1,
                asset_tag="CAM-002",
                unit_status="available",
            ),
            EquipmentUnit(
                unit_id=3,
                equipment_id=1,
                asset_tag="CAM-003",
                unit_status="retired",
            ),
            EquipmentUnit(
                unit_id=4,
                equipment_id=1,
                asset_tag="CAM-004",
                unit_status="maintenance",
                maintenance_cycle=1,
                maintenance_started_at=NOW,
            ),
        ])

        db.flush()

        booking = Booking(
            booking_id=1,
            booking_number="TEST-BOOKING-001",
            user_id=customer.id,
            total_amount=1200,
            status="completed",
            created_at=START,
        )

        db.add(booking)
        db.flush()

        rental = Rental(
            rental_id=1,
            booking_id=1,
            unit_id=1,
            daily_rate_at_booking=600,
            start_at=START,
            end_at=END,
            rental_days=2,
            rental_amount=1200,
            status="returned",
            created_at=START,
        )

        db.add(rental)
        db.commit()

    yield engine

    engine.dispose()


# 建立測試身分
def make_identity(
    role=UserRole.OWNER,
    permissions=None,
    is_active=True,
    number=100,
):

    return AuthenticatedUser(
        external_user_id=f"inspector-{number}",
        username=f"inspector{number}",
        role=role,
        is_active=is_active,
        permissions=frozenset(
            permissions or []
        ),
    )


# 建立預設檢查資料
def make_payload(**kwargs):

    data = {
        "inspection_result": "passed",
        "damage_level": 0,
    }

    data.update(kwargs)

    return InspectionCreate(**data)


# 執行器材檢查
def inspect_unit(
    engine,
    unit_id=1,
    identity=None,
    **kwargs,
):

    if identity is None:
        identity = make_identity()

    with Session(engine) as db:

        return create_inspection(
            db,
            identity,
            unit_id,
            make_payload(**kwargs),
        )


# 查詢檢查紀錄
def read_inspections(
    engine,
    unit_id=1,
    identity=None,
    limit=50,
    offset=0,
):

    if identity is None:
        identity = make_identity()

    with Session(engine) as db:

        return list_inspections(
            db,
            identity,
            unit_id,
            limit=limit,
            offset=offset,
        )


# 計算資料筆數
def count_records(engine, model):

    with Session(engine) as db:

        return db.scalar(
            select(func.count())
            .select_from(model)
        )


# 取得器材狀態
def get_unit_status(engine, unit_id=1):

    with Session(engine) as db:

        return db.get(
            EquipmentUnit,
            unit_id,
        ).unit_status


# 修改測試租借狀態
def set_rental_status(engine, status):

    with Session(engine) as db:

        rental = db.get(Rental, 1)

        rental.status = status

        db.commit()


# 驗證 Service 錯誤
def assert_error(
    error,
    status_code,
    error_code,
):

    assert error.value.status_code == status_code

    assert error.value.error_code == error_code


# 正常檢查測試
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
def test_valid_inspection(
    engine,
    result,
    damage,
):

    inspection = inspect_unit(
        engine,
        inspection_result=result,
        damage_level=damage,
    )

    assert inspection.inspection_result == result
    assert inspection.damage_level == damage
    assert inspection.unit_id == 1
    assert inspection.inspected_at == NOW.replace(
        tzinfo=timezone.utc,
    )
    assert count_records(
        engine,
        Inspection,
    ) == 1
    assert get_unit_status(engine) == "maintenance"
    assert inspection.maintenance_cycle == 1


def test_inspection_with_rental(engine):

    inspection = inspect_unit(
        engine,
        rental_id=1,
    )

    assert inspection.rental_id == 1


def test_inspection_without_rental(engine):

    inspection = inspect_unit(engine)

    assert inspection.rental_id is None


def test_inspection_notes(engine):

    inspection = inspect_unit(
        engine,
        notes="鏡頭與機身功能正常",
    )

    assert inspection.notes == "鏡頭與機身功能正常"


@pytest.mark.parametrize(
    "usage_days",
    [None, 0, 1, 30, 365],
)
def test_usage_days(
    engine,
    usage_days,
):

    inspection = inspect_unit(
        engine,
        usage_days_since_service=usage_days,
    )

    assert (
        inspection.usage_days_since_service
        == usage_days
    )


def test_inspector_identity(engine):

    identity = make_identity(
        number=200,
    )

    inspection = inspect_unit(
        engine,
        identity=identity,
    )

    with Session(engine) as db:

        user = db.get(
            User,
            inspection.inspector_id,
        )

        assert (
            user.external_user_id
            == identity.external_user_id
        )

        assert user.username == identity.username


def test_reuse_inspector_identity(engine):

    first = inspect_unit(engine)

    second = inspect_unit(engine)

    assert first.inspector_id == second.inspector_id

    assert count_records(engine, User) == 2

    assert count_records(engine, Inspection) == 2


def test_reinspection(engine):

    first = inspect_unit(
        engine,
        inspection_result="failed",
        damage_level=3,
    )

    second = inspect_unit(
        engine,
        inspection_result="passed",
        damage_level=0,
    )

    assert first.inspection_result == "failed"

    assert second.inspection_result == "passed"

    assert first.inspection_id != second.inspection_id

    assert get_unit_status(engine) == "maintenance"


# 權限測試
@pytest.mark.security
@pytest.mark.parametrize(
    "role,permissions",
    [
        (UserRole.CUSTOMER, []),
        (UserRole.CUSTOMER, ["update_equipment"]),
        (UserRole.ADMIN, []),
        (UserRole.ADMIN, ["view_products_inventory"]),
        (UserRole.ADMIN, ["manage_equipment"]),
        (UserRole.ADMIN, ["view_rentals"]),
        (UserRole.ADMIN, ["checkout_rentals"]),
        (UserRole.ADMIN, ["return_rentals"]),
        (UserRole.ADMIN, ["update_equipment_status"]),
    ],
)
def test_create_permission_denied(
    engine,
    role,
    permissions,
):

    identity = make_identity(
        role=role,
        permissions=permissions,
    )

    with pytest.raises(
        InspectionServiceError
    ) as error:

        inspect_unit(
            engine,
            identity=identity,
        )

    assert_error(
        error,
        403,
        "permission_denied",
    )

    assert count_records(engine, Inspection) == 0

    assert count_records(engine, User) == 1


@pytest.mark.security
@pytest.mark.parametrize(
    "role",
    [
        UserRole.CUSTOMER,
        UserRole.ADMIN,
        UserRole.OWNER,
    ],
)
def test_inactive_account(engine, role):

    identity = make_identity(
        role=role,
        permissions=["update_equipment"],
        is_active=False,
    )

    with pytest.raises(
        InspectionServiceError
    ) as error:

        inspect_unit(
            engine,
            identity=identity,
        )

    assert_error(
        error,
        403,
        "account_inactive",
    )


@pytest.mark.security
def test_admin_can_create(engine):

    identity = make_identity(
        role=UserRole.ADMIN,
        permissions=["update_equipment"],
    )

    inspection = inspect_unit(
        engine,
        identity=identity,
    )

    assert inspection.inspection_id > 0


@pytest.mark.security
def test_owner_can_create(engine):

    identity = make_identity(
        role=UserRole.OWNER,
    )

    inspection = inspect_unit(
        engine,
        identity=identity,
    )

    assert inspection.inspection_id > 0


# 器材狀態測試
@pytest.mark.parametrize(
    "unit_id,status_code,error_code",
    [
        (999, 404, "equipment_unit_not_found"),
        (2, 409, "equipment_unit_not_in_maintenance"),
        (3, 409, "equipment_unit_retired"),
    ],
)
def test_invalid_unit(
    engine,
    unit_id,
    status_code,
    error_code,
):

    with pytest.raises(
        InspectionServiceError
    ) as error:

        inspect_unit(
            engine,
            unit_id=unit_id,
        )

    assert_error(
        error,
        status_code,
        error_code,
    )

    assert count_records(engine, Inspection) == 0


def test_checked_out_unit(engine):

    set_rental_status(
        engine,
        "checked_out",
    )

    with pytest.raises(
        InspectionServiceError
    ) as error:

        inspect_unit(engine)

    assert_error(
        error,
        409,
        "equipment_unit_checked_out",
    )


@pytest.mark.parametrize(
    "status",
    ["pending", "confirmed", "canceled"],
)
def test_non_checked_out_rental(
    engine,
    status,
):

    set_rental_status(
        engine,
        status,
    )

    inspection = inspect_unit(engine)

    assert inspection.inspection_id > 0

    assert get_unit_status(engine) == "maintenance"


# 租借紀錄驗證
def test_rental_not_found(engine):

    with pytest.raises(
        InspectionServiceError
    ) as error:

        inspect_unit(
            engine,
            rental_id=999,
        )

    assert_error(
        error,
        404,
        "rental_not_found",
    )


def test_rental_unit_mismatch(engine):

    with pytest.raises(
        InspectionServiceError
    ) as error:

        inspect_unit(
            engine,
            unit_id=4,
            rental_id=1,
        )

    assert_error(
        error,
        409,
        "inspection_rental_unit_mismatch",
    )


@pytest.mark.parametrize(
    "status",
    ["pending", "confirmed", "canceled"],
)
def test_rental_not_returned(
    engine,
    status,
):

    set_rental_status(
        engine,
        status,
    )

    with pytest.raises(
        InspectionServiceError
    ) as error:

        inspect_unit(
            engine,
            rental_id=1,
        )

    assert_error(
        error,
        409,
        "rental_not_returned",
    )


# Schema 資料驗證
@pytest.mark.parametrize(
    "data",
    [
        {"damage_level": -1},
        {"damage_level": 4},
        {"damage_level": True},
        {"damage_level": "1"},
        {"damage_level": 1.5},
        {"damage_level": 2},
        {"damage_level": 3},
        {"inspection_result": "unknown"},
        {"inspection_result": ""},
        {"inspection_result": None},
        {"rental_id": 0},
        {"rental_id": -1},
        {"rental_id": True},
        {"rental_id": "1"},
        {"rental_id": 2**63},
        {"usage_days_since_service": -1},
        {"usage_days_since_service": True},
        {"usage_days_since_service": "10"},
        {"usage_days_since_service": 2**63},
        {"notes": "a" * 2001},
    ],
)
def test_invalid_schema(data):

    with pytest.raises(ValidationError):

        make_payload(**data)


@pytest.mark.security
@pytest.mark.parametrize(
    "data",
    [
        {"inspector_id": 999},
        {"inspection_id": 999},
        {"unit_id": 999},
        {"inspected_at": "2030-01-01T00:00:00Z"},
        {"unit_status": "available"},
        {"user_id": 999},
        {"role": "Owner"},
    ],
)
def test_forbidden_fields(data):

    with pytest.raises(ValidationError):

        make_payload(**data)


# 歷史紀錄查詢
def test_empty_inspections(engine):

    assert read_inspections(engine) == []


def test_list_inspections(engine):

    inspect_unit(engine)

    inspect_unit(
        engine,
        inspection_result="failed",
        damage_level=2,
    )

    results = read_inspections(engine)

    assert len(results) == 2

    assert results[0].inspection_result == "failed"

    assert results[1].inspection_result == "passed"


def test_inspection_unit_isolation(engine):

    inspect_unit(engine, unit_id=1)

    inspect_unit(engine, unit_id=4)

    first = read_inspections(
        engine,
        unit_id=1,
    )

    second = read_inspections(
        engine,
        unit_id=4,
    )

    assert len(first) == 1

    assert len(second) == 1

    assert first[0].unit_id == 1

    assert second[0].unit_id == 4


def test_inspection_pagination(engine):

    first = inspect_unit(engine)

    second = inspect_unit(engine)

    third = inspect_unit(engine)

    page_one = read_inspections(
        engine,
        limit=1,
        offset=0,
    )

    page_two = read_inspections(
        engine,
        limit=1,
        offset=1,
    )

    page_three = read_inspections(
        engine,
        limit=1,
        offset=2,
    )

    assert (
        page_one[0].inspection_id
        == third.inspection_id
    )

    assert (
        page_two[0].inspection_id
        == second.inspection_id
    )

    assert (
        page_three[0].inspection_id
        == first.inspection_id
    )


def test_pagination_empty_page(engine):

    inspect_unit(engine)

    assert read_inspections(
        engine,
        offset=100,
    ) == []


@pytest.mark.parametrize(
    "limit,offset",
    [
        (0, 0),
        (-1, 0),
        (101, 0),
        (50, -1),
        (50, 2**63),
    ],
)
def test_invalid_pagination(
    engine,
    limit,
    offset,
):

    with pytest.raises(
        InspectionServiceError
    ) as error:

        read_inspections(
            engine,
            limit=limit,
            offset=offset,
        )

    assert_error(
        error,
        422,
        "invalid_pagination",
    )


def test_list_missing_unit(engine):

    with pytest.raises(
        InspectionServiceError
    ) as error:

        read_inspections(
            engine,
            unit_id=999,
        )

    assert_error(
        error,
        404,
        "equipment_unit_not_found",
    )


@pytest.mark.security
@pytest.mark.parametrize(
    "role,permissions",
    [
        (UserRole.CUSTOMER, []),
        (UserRole.CUSTOMER, ["view_products_inventory"]),
        (UserRole.ADMIN, []),
        (UserRole.ADMIN, ["update_equipment"]),
        (UserRole.ADMIN, ["manage_equipment"]),
        (UserRole.ADMIN, ["view_rentals"]),
    ],
)
def test_list_permission_denied(
    engine,
    role,
    permissions,
):

    identity = make_identity(
        role=role,
        permissions=permissions,
    )

    with pytest.raises(
        InspectionServiceError
    ) as error:

        read_inspections(
            engine,
            identity=identity,
        )

    assert_error(
        error,
        403,
        "permission_denied",
    )


@pytest.mark.security
def test_admin_can_list(engine):

    inspect_unit(engine)

    identity = make_identity(
        role=UserRole.ADMIN,
        permissions=["view_products_inventory"],
    )

    results = read_inspections(
        engine,
        identity=identity,
    )

    assert len(results) == 1


@pytest.mark.security
def test_inactive_owner_cannot_list(engine):

    identity = make_identity(
        is_active=False,
    )

    with pytest.raises(
        InspectionServiceError
    ) as error:

        read_inspections(
            engine,
            identity=identity,
        )

    assert_error(
        error,
        403,
        "account_inactive",
    )


# 最新檢查紀錄
def test_latest_inspection_empty(engine):

    with Session(engine) as db:

        assert get_latest_inspection(
            db,
            1,
        ) is None


def test_latest_inspection_same_time(engine):

    first = inspect_unit(engine)

    second = inspect_unit(engine)

    with Session(engine) as db:

        latest = get_latest_inspection(
            db,
            1,
        )

        assert (
            latest.inspection_id
            == second.inspection_id
        )

        assert (
            latest.inspection_id
            != first.inspection_id
        )


def test_latest_inspection_by_time(
    engine,
    monkeypatch,
):

    inspect_unit(engine)

    monkeypatch.setattr(
        availability_service,
        "utc_now",
        lambda: datetime(2030, 1, 11, 2, 0),
    )

    second = inspect_unit(engine)

    with Session(engine) as db:

        latest = get_latest_inspection(
            db,
            1,
        )

        assert (
            latest.inspection_id
            == second.inspection_id
        )


def test_latest_inspection_unit_isolation(engine):

    first = inspect_unit(
        engine,
        unit_id=1,
    )

    inspect_unit(
        engine,
        unit_id=4,
    )

    with Session(engine) as db:

        latest = get_latest_inspection(
            db,
            1,
        )

        assert (
            latest.inspection_id
            == first.inspection_id
        )


# 資料庫交易測試
def test_rollback_after_flush(
    engine,
    monkeypatch,
):

    original_users = count_records(
        engine,
        User,
    )

    original_roles = count_records(
        engine,
        Role,
    )

    def force_failure(inspection):

        raise RuntimeError(
            "Simulated inspection failure"
        )

    monkeypatch.setattr(
        inspection_service,
        "build_inspection_read",
        force_failure,
    )

    with pytest.raises(
        RuntimeError,
        match="Simulated inspection failure",
    ):

        inspect_unit(engine)

    assert count_records(
        engine,
        Inspection,
    ) == 0

    assert count_records(
        engine,
        User,
    ) == original_users

    assert count_records(
        engine,
        Role,
    ) == original_roles

    assert get_unit_status(engine) == "maintenance"


def test_failed_validation_does_not_create_user(
    engine,
):

    with pytest.raises(InspectionServiceError):

        inspect_unit(
            engine,
            unit_id=999,
        )

    assert count_records(engine, User) == 1

    assert count_records(engine, Inspection) == 0


def test_user_identity_conflict(engine):

    identity = AuthenticatedUser(
        external_user_id="different-external-id",
        username="customer001",
        role=UserRole.OWNER,
        is_active=True,
    )

    with pytest.raises(
        InspectionServiceError
    ) as error:

        inspect_unit(
            engine,
            identity=identity,
        )

    assert_error(
        error,
        409,
        "user_identity_conflict",
    )

    assert count_records(engine, User) == 1

    assert count_records(engine, Inspection) == 0


# 狀態保護
def test_inspection_does_not_modify_rental(engine):

    inspect_unit(
        engine,
        rental_id=1,
    )

    with Session(engine) as db:

        rental = db.get(Rental, 1)

        booking = db.get(Booking, 1)

        assert rental.status == "returned"

        assert booking.status == "completed"


def test_passed_inspection_keeps_maintenance(engine):

    inspect_unit(
        engine,
        inspection_result="passed",
        damage_level=0,
    )

    assert get_unit_status(engine) == "maintenance"


def test_failed_inspection_keeps_maintenance(engine):

    inspect_unit(
        engine,
        inspection_result="failed",
        damage_level=3,
    )

    assert get_unit_status(engine) == "maintenance"


# 並行檢查測試
def test_concurrent_inspections(engine):

    def worker(number):

        return inspect_unit(
            engine,
            identity=make_identity(
                number=number,
            ),
        )

    with ThreadPoolExecutor(
        max_workers=2
    ) as executor:

        results = list(
            executor.map(
                worker,
                [101, 102],
            )
        )

    assert len(results) == 2

    assert (
        results[0].inspection_id
        != results[1].inspection_id
    )

    assert count_records(
        engine,
        Inspection,
    ) == 2

    assert get_unit_status(engine) == "maintenance"


def test_concurrent_same_inspector(engine):

    def worker(number):

        return inspect_unit(
            engine,
            identity=make_identity(
                number=100,
            ),
        )

    with ThreadPoolExecutor(
        max_workers=2
    ) as executor:

        results = list(
            executor.map(
                worker,
                [1, 2],
            )
        )

    assert (
        results[0].inspector_id
        == results[1].inspector_id
    )

    assert count_records(engine, User) == 2

    assert count_records(engine, Inspection) == 2


KEY = str(uuid5(NAMESPACE_URL, "inspection-service-replay-test"))


def keyed(engine, key=KEY, identity=None, unit=1, cycle=1, **payload):
    with Session(engine) as db:
        return create_inspection(db, identity or make_identity(), unit, make_payload(**payload),
                                 request_key=key, expected_cycle=cycle)


def test_keyed_replay_preserves_record_and_damage_alert_after_cycle_change(engine):
    from app.models import Alert
    first = keyed(engine, inspection_result="failed", damage_level=3)
    assert keyed(engine, key=KEY.upper(), inspection_result="failed", damage_level=3) == first
    with Session(engine) as db:
        unit = db.get(EquipmentUnit, 1)
        unit.maintenance_cycle = 2
        unit.unit_status = "available"
        db.commit()
    assert keyed(engine, inspection_result="failed", damage_level=3) == first
    assert count_records(engine, Inspection) == 1
    assert count_records(engine, Alert) == 1
    assert get_unit_status(engine) == "available"


@pytest.mark.security
@pytest.mark.parametrize("change", [
    {"identity": make_identity(number=101)}, {"unit": 4}, {"cycle": 2},
    {"notes": "changed"}, {"damage_level": 1}, {"inspection_result": "failed"},
    {"usage_days_since_service": 0}, {"rental_id": 1},
])
def test_key_reuse_conflict_is_generic(engine, change):
    keyed(engine)
    with pytest.raises(InspectionServiceError) as exc:
        keyed(engine, **change)
    assert exc.value.status_code == 409
    assert exc.value.error_code == "idempotency_conflict"
    assert count_records(engine, Inspection) == 1


@pytest.mark.security
def test_replay_requires_current_permission(engine):
    keyed(engine)
    for who in (make_identity(role=UserRole.ADMIN), make_identity(is_active=False)):
        with pytest.raises(InspectionServiceError) as exc:
            keyed(engine, identity=who)
        assert exc.value.status_code == 403
    assert count_records(engine, Inspection) == 1


def test_uncommitted_request_cannot_land_in_new_cycle(engine):
    with Session(engine) as db:
        db.get(EquipmentUnit, 1).maintenance_cycle = 2
        db.commit()
    with pytest.raises(InspectionServiceError) as exc:
        keyed(engine)
    assert exc.value.error_code == "inspection_cycle_mismatch"
    assert count_records(engine, Inspection) == 0
    assert keyed(engine, cycle=2).maintenance_cycle == 2


def test_concurrent_same_key_creates_one_record_and_alert(engine):
    from app.models import Alert
    with ThreadPoolExecutor(max_workers=2) as pool:
        rows = list(pool.map(lambda _: keyed(engine, inspection_result="failed", damage_level=2), range(2)))
    assert rows[0] == rows[1]
    assert count_records(engine, Inspection) == 1
    assert count_records(engine, Alert) == 1


def test_key_rolled_back_with_inspection_and_alert(engine, monkeypatch):
    from app.models import Alert
    real = inspection_service.record_damage

    def fail(db, inspection):
        real(db, inspection)
        db.flush()
        raise RuntimeError("simulated failure")

    monkeypatch.setattr(inspection_service, "record_damage", fail)
    with pytest.raises(RuntimeError):
        keyed(engine, inspection_result="failed", damage_level=2)
    assert count_records(engine, Inspection) == count_records(engine, Alert) == 0
    monkeypatch.setattr(inspection_service, "record_damage", real)
    keyed(engine, inspection_result="failed", damage_level=2)
    assert count_records(engine, Inspection) == count_records(engine, Alert) == 1


def test_distinct_keys_and_unkeyed_legacy_are_distinct(engine):
    first = keyed(engine)
    second = keyed(engine, key=str(uuid4()))
    third = inspect_unit(engine)
    fourth = inspect_unit(engine)
    assert len({row.inspection_id for row in (first, second, third, fourth)}) == 4
