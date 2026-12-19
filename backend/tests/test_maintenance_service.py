
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest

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
from app.services import maintenance_service

from app.services.inspection_service import (
    InspectionServiceError,
    create_inspection,
)

from app.services.maintenance_service import (
    MaintenanceServiceError,
    enter_maintenance,
    release_equipment_unit,
)

from app.services.transaction_service import (
    begin_write_transaction,
)

from accounts import account_id, seed_accounts


NOW = datetime(2030, 1, 10, 2, 0)

MAINTENANCE_START = NOW - timedelta(hours=1)

OLD_TIME = NOW - timedelta(days=1)

FUTURE_TIME = NOW + timedelta(days=1)


# 測試資料庫
@pytest.fixture
def engine(tmp_path, monkeypatch):

    engine = make_engine(
        f"sqlite:///{tmp_path / 'maintenance_test.db'}"
    )

    Base.metadata.create_all(engine)

    monkeypatch.setattr(
        availability_service,
        "utc_now",
        lambda: NOW,
    )

    with Session(engine) as db:

        role = Role(name="Owner")

        db.add(role)
        db.flush()

        user = User(
            id=1,
            username="owner001",
            password_hash=None,
            role_id=role.id,
            is_active=True,
        )

        equipment = Equipment(
            equipment_id=1,
            name="Camera A",
            category="Camera",
            daily_rate=600,
            description="Maintenance test camera",
            is_listed=True,
        )

        db.add_all([user, equipment])
        db.flush()

        db.add_all([
            EquipmentUnit(
                unit_id=1,
                equipment_id=1,
                asset_tag="CAM-001",
                unit_status="maintenance",
                maintenance_cycle=2,
                maintenance_started_at=MAINTENANCE_START,
            ),
            EquipmentUnit(
                unit_id=2,
                equipment_id=1,
                asset_tag="CAM-002",
                unit_status="available",
                maintenance_cycle=0,
            ),
            EquipmentUnit(
                unit_id=3,
                equipment_id=1,
                asset_tag="CAM-003",
                unit_status="retired",
                maintenance_cycle=1,
            ),
            EquipmentUnit(
                unit_id=4,
                equipment_id=1,
                asset_tag="CAM-004",
                unit_status="maintenance",
                maintenance_cycle=1,
                maintenance_started_at=MAINTENANCE_START,
            ),
        ])

        db.commit()

    seed_accounts(engine, "owner001")

    yield engine

    engine.dispose()


# 建立測試身分
def make_identity(
    role=UserRole.OWNER,
    permissions=None,
    is_active=True,
):

    return AuthenticatedUser(
        user_id=account_id(1, role),
        username="owner001",
        role=role,
        is_active=is_active,
        permissions=frozenset(permissions or []),
    )


# 建立器材檢查紀錄
def add_inspection(
    engine,
    unit_id=1,
    cycle=2,
    result="passed",
    damage=0,
    inspected_at=NOW,
):

    with Session(engine) as db:

        inspection = Inspection(
            unit_id=unit_id,
            inspector_id=1,
            rental_id=None,
            inspected_at=inspected_at,
            inspection_result=result,
            damage_level=damage,
            maintenance_cycle=cycle,
        )

        db.add(inspection)
        db.flush()

        inspection_id = inspection.inspection_id

        db.commit()

        return inspection_id


# 執行恢復出租
def release_unit(
    engine,
    unit_id=1,
    identity=None,
):

    if identity is None:
        identity = make_identity()

    with Session(engine) as db:

        return release_equipment_unit(
            db,
            identity,
            unit_id,
        )


# 取得器材狀態及維護週期
def get_unit_state(engine, unit_id=1):

    with Session(engine) as db:

        unit = db.get(
            EquipmentUnit,
            unit_id,
        )

        return (
            unit.unit_status,
            unit.maintenance_cycle,
            unit.maintenance_started_at,
        )


# 修改測試資料
def update_unit(engine, unit_id=1, **kwargs):

    with Session(engine) as db:

        unit = db.get(
            EquipmentUnit,
            unit_id,
        )

        for key, value in kwargs.items():
            setattr(unit, key, value)

        db.commit()


# 建立測試租借紀錄
def add_rental(
    engine,
    rental_status,
    booking_status="confirmed",
    unit_id=1,
):

    with Session(engine) as db:

        booking = Booking(
            booking_number="MAINTENANCE-TEST-001",
            user_id=1,
            total_amount=600,
            status=booking_status,
            created_at=NOW,
        )

        db.add(booking)
        db.flush()

        rental = Rental(
            booking_id=booking.booking_id,
            unit_id=unit_id,
            daily_rate_at_booking=600,
            start_at=FUTURE_TIME,
            end_at=FUTURE_TIME + timedelta(days=1),
            rental_days=1,
            rental_amount=600,
            status=rental_status,
            created_at=NOW,
        )

        db.add(rental)
        db.flush()

        rental_id = rental.rental_id

        db.commit()

        return rental_id


# 計算檢查紀錄數量
def count_inspections(engine):

    with Session(engine) as db:

        return db.scalar(
            select(func.count())
            .select_from(Inspection)
        )


# 驗證 Service 錯誤
def assert_error(error, status_code, error_code):

    assert error.value.status_code == status_code

    assert error.value.error_code == error_code


# 執行進入維護
def start_maintenance(
    engine,
    unit_id=1,
    restart_cycle=False,
    now=NOW,
):

    with Session(engine) as db:

        begin_write_transaction(db)

        unit = db.get(
            EquipmentUnit,
            unit_id,
        )

        changed = enter_maintenance(
            unit,
            now,
            restart_cycle=restart_cycle,
        )

        db.commit()

        return changed


# 維護週期測試
def test_first_maintenance(engine):

    changed = start_maintenance(
        engine,
        unit_id=2,
    )

    assert changed is True

    assert get_unit_state(engine, 2) == (
        "maintenance",
        1,
        NOW,
    )


def test_repeated_maintenance(engine):

    changed = start_maintenance(engine)

    assert changed is False

    assert get_unit_state(engine) == (
        "maintenance",
        2,
        MAINTENANCE_START,
    )


def test_restart_maintenance_cycle(engine):

    changed = start_maintenance(
        engine,
        restart_cycle=True,
    )

    assert changed is True

    assert get_unit_state(engine) == (
        "maintenance",
        3,
        NOW,
    )


def test_initialize_untracked_maintenance(engine):

    update_unit(
        engine,
        maintenance_cycle=0,
        maintenance_started_at=None,
    )

    changed = start_maintenance(engine)

    assert changed is True

    assert get_unit_state(engine) == (
        "maintenance",
        1,
        NOW,
    )


def test_repair_missing_start_time(engine):

    update_unit(
        engine,
        maintenance_started_at=None,
    )

    changed = start_maintenance(engine)

    assert changed is True

    assert get_unit_state(engine) == (
        "maintenance",
        3,
        NOW,
    )


def test_retired_cannot_enter_maintenance(engine):

    with pytest.raises(
        MaintenanceServiceError
    ) as error:

        start_maintenance(
            engine,
            unit_id=3,
        )

    assert_error(
        error,
        409,
        "equipment_unit_retired",
    )


def test_invalid_maintenance_time(engine):

    with pytest.raises(
        MaintenanceServiceError
    ) as error:

        start_maintenance(
            engine,
            unit_id=2,
            now=NOW.replace(tzinfo=timezone.utc),
        )

    assert_error(
        error,
        422,
        "invalid_maintenance_time",
    )


def test_maintenance_cycle_overflow(engine):

    update_unit(
        engine,
        unit_id=2,
        maintenance_cycle=2**63 - 1,
    )

    with pytest.raises(
        MaintenanceServiceError
    ) as error:

        start_maintenance(
            engine,
            unit_id=2,
        )

    assert_error(
        error,
        409,
        "maintenance_cycle_overflow",
    )


def test_negative_maintenance_cycle():

    unit = EquipmentUnit(
        unit_status="available",
        maintenance_cycle=-1,
    )

    with pytest.raises(
        MaintenanceServiceError
    ) as error:

        enter_maintenance(unit, NOW)

    assert_error(
        error,
        409,
        "invalid_maintenance_cycle",
    )


def test_unknown_unit_status():

    unit = EquipmentUnit(
        unit_status="unknown",
        maintenance_cycle=0,
    )

    with pytest.raises(
        MaintenanceServiceError
    ) as error:

        enter_maintenance(unit, NOW)

    assert_error(
        error,
        409,
        "invalid_equipment_unit_status",
    )


# 正常恢復出租
@pytest.mark.parametrize("damage", [0, 1])
def test_release_success(engine, damage):

    add_inspection(
        engine,
        damage=damage,
    )

    result = release_unit(engine)

    assert result.unit_status == "available"

    assert get_unit_state(engine) == (
        "available",
        2,
        None,
    )

    assert count_inspections(engine) == 1


def test_release_preserves_cycle(engine):

    add_inspection(engine)

    release_unit(engine)

    status, cycle, started_at = get_unit_state(engine)

    assert status == "available"
    assert cycle == 2
    assert started_at is None


def test_release_preserves_inspection(engine):

    inspection_id = add_inspection(engine)

    release_unit(engine)

    with Session(engine) as db:

        inspection = db.get(
            Inspection,
            inspection_id,
        )

        assert inspection is not None

        assert inspection.maintenance_cycle == 2

        assert inspection.inspection_result == "passed"


def test_repeated_release(engine):

    add_inspection(engine)

    release_unit(engine)

    with pytest.raises(
        MaintenanceServiceError
    ) as error:

        release_unit(engine)

    assert_error(
        error,
        409,
        "equipment_unit_not_in_maintenance",
    )

    assert get_unit_state(engine) == (
        "available",
        2,
        None,
    )


# 器材狀態驗證
@pytest.mark.parametrize(
    "unit_id,status_code,error_code",
    [
        (999, 404, "equipment_unit_not_found"),
        (2, 409, "equipment_unit_not_in_maintenance"),
        (3, 409, "equipment_unit_retired"),
    ],
)
def test_invalid_release_unit(
    engine,
    unit_id,
    status_code,
    error_code,
):

    with pytest.raises(
        MaintenanceServiceError
    ) as error:

        release_unit(
            engine,
            unit_id=unit_id,
        )

    assert_error(
        error,
        status_code,
        error_code,
    )


# 權限驗證
@pytest.mark.security
@pytest.mark.parametrize(
    "role,permissions",
    [
        (UserRole.CUSTOMER, []),
        (UserRole.CUSTOMER, ["update_equipment"]),
        (UserRole.ADMIN, []),
        (UserRole.ADMIN, ["manage_equipment"]),
        (UserRole.ADMIN, ["view_products_inventory"]),
        (UserRole.ADMIN, ["checkout_rentals"]),
        (UserRole.ADMIN, ["return_rentals"]),
        (UserRole.ADMIN, ["update_equipment_status"]),
    ],
)
def test_release_permission_denied(
    engine,
    role,
    permissions,
):

    add_inspection(engine)

    identity = make_identity(
        role=role,
        permissions=permissions,
    )

    with pytest.raises(
        MaintenanceServiceError
    ) as error:

        release_unit(
            engine,
            identity=identity,
        )

    assert_error(
        error,
        403,
        "permission_denied",
    )

    assert get_unit_state(engine)[0] == "maintenance"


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

    add_inspection(engine)

    identity = make_identity(
        role=role,
        permissions=["update_equipment"],
        is_active=False,
    )

    with pytest.raises(
        MaintenanceServiceError
    ) as error:

        release_unit(
            engine,
            identity=identity,
        )

    assert_error(
        error,
        403,
        "account_inactive",
    )


@pytest.mark.security
def test_admin_can_release(engine):

    add_inspection(engine)

    identity = make_identity(
        role=UserRole.ADMIN,
        permissions=["update_equipment"],
    )

    result = release_unit(
        engine,
        identity=identity,
    )

    assert result.unit_status == "available"


@pytest.mark.security
def test_owner_can_release(engine):

    add_inspection(engine)

    result = release_unit(
        engine,
        identity=make_identity(
            role=UserRole.OWNER,
        ),
    )

    assert result.unit_status == "available"


# 維護週期驗證
def test_inspection_required(engine):

    with pytest.raises(
        MaintenanceServiceError
    ) as error:

        release_unit(engine)

    assert_error(
        error,
        409,
        "inspection_required",
    )


@pytest.mark.parametrize(
    "cycle",
    [None, 1, 3, 100],
)
def test_inspection_cycle_mismatch(engine, cycle):

    add_inspection(
        engine,
        cycle=cycle,
    )

    with pytest.raises(
        MaintenanceServiceError
    ) as error:

        release_unit(engine)

    assert_error(
        error,
        409,
        "inspection_cycle_mismatch",
    )


def test_inspection_from_other_unit(engine):

    add_inspection(
        engine,
        unit_id=4,
        cycle=1,
    )

    with pytest.raises(
        MaintenanceServiceError
    ) as error:

        release_unit(engine)

    assert_error(
        error,
        409,
        "inspection_required",
    )


def test_invalid_cycle_zero(engine):

    update_unit(
        engine,
        maintenance_cycle=0,
    )

    add_inspection(engine)

    with pytest.raises(
        MaintenanceServiceError
    ) as error:

        release_unit(engine)

    assert_error(
        error,
        409,
        "invalid_maintenance_cycle",
    )


def test_missing_maintenance_start(engine):

    update_unit(
        engine,
        maintenance_started_at=None,
    )

    add_inspection(engine)

    with pytest.raises(
        MaintenanceServiceError
    ) as error:

        release_unit(engine)

    assert_error(
        error,
        409,
        "invalid_maintenance_cycle",
    )


# 時間驗證
def test_stale_inspection(engine):

    add_inspection(
        engine,
        inspected_at=OLD_TIME,
    )

    with pytest.raises(
        MaintenanceServiceError
    ) as error:

        release_unit(engine)

    assert_error(
        error,
        409,
        "stale_inspection",
    )


def test_future_inspection(engine):

    add_inspection(
        engine,
        inspected_at=FUTURE_TIME,
    )

    with pytest.raises(
        MaintenanceServiceError
    ) as error:

        release_unit(engine)

    assert_error(
        error,
        409,
        "invalid_inspection_time",
    )


def test_future_maintenance_start(engine):

    update_unit(
        engine,
        maintenance_started_at=FUTURE_TIME,
    )

    add_inspection(engine)

    with pytest.raises(
        MaintenanceServiceError
    ) as error:

        release_unit(engine)

    assert_error(
        error,
        409,
        "invalid_maintenance_time",
    )


@pytest.mark.parametrize(
    "inspected_at",
    [MAINTENANCE_START, NOW],
)
def test_valid_time_boundaries(
    engine,
    inspected_at,
):

    add_inspection(
        engine,
        inspected_at=inspected_at,
    )

    assert (
        release_unit(engine).unit_status
        == "available"
    )


# 檢查結果與損壞程度
@pytest.mark.parametrize(
    "damage",
    [0, 1, 2, 3],
)
def test_failed_inspection(engine, damage):

    add_inspection(
        engine,
        result="failed",
        damage=damage,
    )

    with pytest.raises(
        MaintenanceServiceError
    ) as error:

        release_unit(engine)

    assert_error(
        error,
        409,
        "inspection_not_passed",
    )


@pytest.mark.parametrize("damage", [2, 3])
def test_invalid_passed_damage(engine, damage):

    # 直接寫入資料庫，
    # 模擬異常或舊版檢查資料
    add_inspection(
        engine,
        result="passed",
        damage=damage,
    )

    with pytest.raises(
        MaintenanceServiceError
    ) as error:

        release_unit(engine)

    assert_error(
        error,
        409,
        "equipment_damage_not_acceptable",
    )


def test_latest_failed_inspection_blocks_release(engine):

    add_inspection(
        engine,
        inspected_at=MAINTENANCE_START,
        result="passed",
    )

    add_inspection(
        engine,
        inspected_at=NOW,
        result="failed",
    )

    with pytest.raises(
        MaintenanceServiceError
    ) as error:

        release_unit(engine)

    assert_error(
        error,
        409,
        "inspection_not_passed",
    )


def test_latest_passed_after_failed(engine):

    add_inspection(
        engine,
        inspected_at=MAINTENANCE_START,
        result="failed",
        damage=3,
    )

    add_inspection(
        engine,
        inspected_at=NOW,
        result="passed",
        damage=0,
    )

    assert (
        release_unit(engine).unit_status
        == "available"
    )


def test_same_time_latest_failed(engine):

    add_inspection(
        engine,
        result="passed",
    )

    add_inspection(
        engine,
        result="failed",
    )

    with pytest.raises(
        MaintenanceServiceError
    ) as error:

        release_unit(engine)

    assert_error(
        error,
        409,
        "inspection_not_passed",
    )


def test_same_time_latest_passed(engine):

    add_inspection(
        engine,
        result="failed",
    )

    add_inspection(
        engine,
        result="passed",
    )

    assert (
        release_unit(engine).unit_status
        == "available"
    )


# 租借紀錄保護
@pytest.mark.parametrize(
    "booking_status",
    ["confirmed", "completed", "canceled"],
)
def test_checked_out_blocks_release(
    engine,
    booking_status,
):

    add_inspection(engine)

    add_rental(
        engine,
        rental_status="checked_out",
        booking_status=booking_status,
    )

    with pytest.raises(
        MaintenanceServiceError
    ) as error:

        release_unit(engine)

    assert_error(
        error,
        409,
        "equipment_unit_checked_out",
    )


@pytest.mark.parametrize(
    "rental_status,booking_status",
    [
        ("pending", "pending_payment"),
        ("confirmed", "confirmed"),
        ("returned", "completed"),
        ("canceled", "canceled"),
    ],
)
def test_other_rental_status_allows_release(
    engine,
    rental_status,
    booking_status,
):

    add_inspection(engine)

    rental_id = add_rental(
        engine,
        rental_status=rental_status,
        booking_status=booking_status,
    )

    result = release_unit(engine)

    assert result.unit_status == "available"

    with Session(engine) as db:

        rental = db.get(
            Rental,
            rental_id,
        )

        assert rental.status == rental_status

        booking = db.get(
            Booking,
            rental.booking_id,
        )

        assert booking.status == booking_status


def test_other_unit_checked_out(engine):

    add_inspection(engine)

    add_rental(
        engine,
        rental_status="checked_out",
        unit_id=4,
    )

    assert (
        release_unit(engine).unit_status
        == "available"
    )


# 交易保護
def test_release_rollback_after_flush(
    engine,
    monkeypatch,
):

    add_inspection(engine)

    original_state = get_unit_state(engine)

    class FailingRead:

        @staticmethod
        def model_validate(unit):

            raise RuntimeError(
                "Simulated release failure"
            )

    monkeypatch.setattr(
        maintenance_service,
        "EquipmentUnitRead",
        FailingRead,
    )

    with pytest.raises(
        RuntimeError,
        match="Simulated release failure",
    ):

        release_unit(engine)

    assert get_unit_state(engine) == original_state

    assert count_inspections(engine) == 1


def test_failed_release_keeps_unit_state(engine):

    add_inspection(
        engine,
        result="failed",
    )

    original_state = get_unit_state(engine)

    with pytest.raises(MaintenanceServiceError):

        release_unit(engine)

    assert get_unit_state(engine) == original_state

    assert count_inspections(engine) == 1


# 維護生命週期
def test_second_cycle_rejects_old_inspection(engine):

    add_inspection(engine)

    release_unit(engine)

    start_maintenance(engine)

    assert get_unit_state(engine) == (
        "maintenance",
        3,
        NOW,
    )

    with pytest.raises(
        MaintenanceServiceError
    ) as error:

        release_unit(engine)

    assert_error(
        error,
        409,
        "inspection_cycle_mismatch",
    )


def test_second_cycle_new_inspection(engine):

    add_inspection(engine)

    release_unit(engine)

    start_maintenance(engine)

    with Session(engine) as db:

        inspection = create_inspection(
            db,
            make_identity(),
            1,
            InspectionCreate(
                inspection_result="passed",
                damage_level=0,
            ),
        )

    assert inspection.maintenance_cycle == 3

    result = release_unit(engine)

    assert result.unit_status == "available"

    assert get_unit_state(engine) == (
        "available",
        3,
        None,
    )

    assert count_inspections(engine) == 2


def test_restart_invalidates_previous_inspection(engine):

    add_inspection(engine)

    start_maintenance(
        engine,
        restart_cycle=True,
    )

    with pytest.raises(
        MaintenanceServiceError
    ) as error:

        release_unit(engine)

    assert_error(
        error,
        409,
        "inspection_cycle_mismatch",
    )


def test_inspection_records_current_cycle(engine):

    with Session(engine) as db:

        inspection = create_inspection(
            db,
            make_identity(),
            1,
            InspectionCreate(
                inspection_result="passed",
                damage_level=0,
            ),
        )

    assert inspection.maintenance_cycle == 2

    assert get_unit_state(engine)[0] == "maintenance"


@pytest.mark.security
def test_client_cannot_set_maintenance_cycle():

    from pydantic import ValidationError

    with pytest.raises(ValidationError):

        InspectionCreate(
            inspection_result="passed",
            damage_level=0,
            maintenance_cycle=999,
        )


# 並行操作測試
def test_concurrent_release(engine):

    add_inspection(engine)

    def worker():

        try:

            release_unit(engine)

            return "success"

        except MaintenanceServiceError as exc:

            return exc.error_code

    with ThreadPoolExecutor(
        max_workers=2
    ) as executor:

        first = executor.submit(worker)

        second = executor.submit(worker)

        results = [
            first.result(),
            second.result(),
        ]

    assert results.count("success") == 1

    assert results.count(
        "equipment_unit_not_in_maintenance"
    ) == 1

    assert get_unit_state(engine) == (
        "available",
        2,
        None,
    )


def test_concurrent_enter_maintenance(engine):

    def worker():

        return start_maintenance(
            engine,
            unit_id=2,
        )

    with ThreadPoolExecutor(
        max_workers=2
    ) as executor:

        first = executor.submit(worker)

        second = executor.submit(worker)

        results = [
            first.result(),
            second.result(),
        ]

    assert results.count(True) == 1

    assert results.count(False) == 1

    assert get_unit_state(engine, 2) == (
        "maintenance",
        1,
        NOW,
    )


def test_concurrent_failed_inspection_and_release(
    engine,
):

    add_inspection(engine)

    def inspection_worker():

        try:

            with Session(engine) as db:

                create_inspection(
                    db,
                    make_identity(),
                    1,
                    InspectionCreate(
                        inspection_result="failed",
                        damage_level=3,
                    ),
                )

            return "inspection_created"

        except InspectionServiceError as exc:

            return exc.error_code

    def release_worker():

        try:

            release_unit(engine)

            return "release_success"

        except MaintenanceServiceError as exc:

            return exc.error_code

    with ThreadPoolExecutor(
        max_workers=2
    ) as executor:

        inspection_future = executor.submit(
            inspection_worker
        )

        release_future = executor.submit(
            release_worker
        )

        inspection_result = inspection_future.result()

        release_result = release_future.result()

    if inspection_result == "inspection_created":

        assert release_result == "inspection_not_passed"

        assert get_unit_state(engine)[0] == "maintenance"

        assert count_inspections(engine) == 2

    else:

        assert (
            inspection_result
            == "equipment_unit_not_in_maintenance"
        )

        assert release_result == "release_success"

        assert get_unit_state(engine)[0] == "available"

        assert count_inspections(engine) == 1
