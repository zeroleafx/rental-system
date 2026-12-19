
from pathlib import Path

import pytest

from alembic import command
from alembic.config import Config

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from app import database
from app.database import make_engine
from app.auth.schemas import AuthenticatedUser, UserRole
from app.services.maintenance_service import (
    MaintenanceServiceError,
    release_equipment_unit,
)

from app.services.inspection_service import (
    create_inspection,
)

from app.schemas.inspection import InspectionCreate


OLD_REVISION = "0004_external_user_identity"

NEW_REVISION = "0005_maintenance_cycle"

BACKEND_DIR = Path(__file__).resolve().parents[1]


def make_alembic_config():

    config = Config(
        str(BACKEND_DIR / "alembic.ini")
    )

    config.set_main_option(
        "script_location",
        str(BACKEND_DIR / "migrations"),
    )

    return config


# 建立舊版資料庫
@pytest.fixture
def legacy_database(tmp_path, monkeypatch):

    database_path = tmp_path / "legacy.db"

    database_url = f"sqlite:///{database_path}"

    monkeypatch.setenv(
        "DATABASE_URL",
        database_url,
    )

    # 建立獨立測試資料庫
    engine = make_engine(database_url)

    # 讓 Alembic 使用同一個測試 engine
    monkeypatch.setattr(
        database,
        "engine",
        engine,
    )

    config = make_alembic_config()

    config.set_main_option(
        "sqlalchemy.url",
        database_url,
    )

    command.upgrade(
        config,
        OLD_REVISION,
    )

    # 確認 Migration 確實執行在測試資料庫
    with engine.connect() as connection:

        revision = connection.execute(
            text("SELECT version_num FROM alembic_version")
        ).scalar_one()

        assert revision == OLD_REVISION

    with engine.begin() as connection:

        # 使用者角色
        connection.execute(text("""
            INSERT INTO roles (id, name)
            VALUES (1, 'Owner')
        """))

        # 舊版使用者
        connection.execute(text("""
            INSERT INTO users (
                id,
                external_user_id,
                username,
                password_hash,
                role_id,
                is_active,
                created_at
            )
            VALUES (
                1,
                'legacy-owner-001',
                'legacy_owner',
                NULL,
                1,
                1,
                '2029-12-01 00:00:00'
            )
        """))

        # 器材種類
        connection.execute(text("""
            INSERT INTO equipment (
                equipment_id,
                name,
                category,
                daily_rate,
                description,
                is_listed
            )
            VALUES (
                1,
                'Camera A',
                'Camera',
                600,
                'Legacy equipment',
                1
            )
        """))

        # 三種器材狀態
        connection.execute(text("""
            INSERT INTO equipment_units (
                unit_id,
                equipment_id,
                asset_tag,
                unit_status
            )
            VALUES
                (1, 1, 'CAM-001', 'available'),
                (2, 1, 'CAM-002', 'maintenance'),
                (3, 1, 'CAM-003', 'retired')
        """))

        # 已完成租借單
        connection.execute(text("""
            INSERT INTO bookings (
                booking_id,
                booking_number,
                user_id,
                total_amount,
                status,
                created_at
            )
            VALUES (
                1,
                'LEGACY-BOOKING-001',
                1,
                1200,
                'completed',
                '2029-12-01 00:00:00'
            )
        """))

        # 已歸還器材
        connection.execute(text("""
            INSERT INTO rentals (
                rental_id,
                booking_id,
                unit_id,
                daily_rate_at_booking,
                start_at,
                end_at,
                rental_days,
                rental_amount,
                status,
                created_at
            )
            VALUES (
                1,
                1,
                2,
                600,
                '2029-12-01 00:00:00',
                '2029-12-03 00:00:00',
                2,
                1200,
                'returned',
                '2029-12-01 00:00:00'
            )
        """))

        # 舊版檢查紀錄
        connection.execute(text("""
            INSERT INTO inspections (
                inspection_id,
                unit_id,
                rental_id,
                inspector_id,
                inspected_at,
                inspection_result,
                damage_level,
                notes,
                usage_days_since_service
            )
            VALUES (
                1,
                2,
                1,
                1,
                '2029-12-03 01:00:00',
                'passed',
                0,
                'Legacy inspection',
                2
            )
        """))

        # 歸還事件
        connection.execute(text("""
            INSERT INTO rental_events (
                event_id,
                rental_id,
                event_type,
                occurred_at,
                notes
            )
            VALUES (
                1,
                1,
                'returned',
                '2029-12-03 00:00:00',
                'Legacy return'
            )
        """))

        # 付款紀錄
        connection.execute(text("""
            INSERT INTO payments (
                payment_id,
                booking_id,
                provider,
                merchant_trade_no,
                provider_trade_no,
                amount,
                status,
                payment_type,
                paid_at,
                created_at
            )
            VALUES (
                1,
                1,
                'ecpay',
                'LEGACY-MERCHANT-001',
                'LEGACY-PROVIDER-001',
                1200,
                'paid',
                'credit',
                '2029-12-01 00:00:00',
                '2029-12-01 00:00:00'
            )
        """))

        # 異常警示紀錄
        connection.execute(text("""
            INSERT INTO alerts (
                alert_id,
                unit_id,
                rental_id,
                alert_type,
                severity,
                status,
                message,
                created_at
            )
            VALUES (
                1,
                2,
                1,
                'damage',
                'high',
                'resolved',
                'Legacy damage alert',
                '2029-12-03 00:00:00'
            )
        """))

    yield engine, config

    engine.dispose()


@pytest.fixture
def upgraded_database(legacy_database):

    engine, config = legacy_database

    command.upgrade(
        config,
        NEW_REVISION,
    )

    return engine, config


def make_owner():

    return AuthenticatedUser(
        user_id=1,
        username="legacy_owner",
        role=UserRole.OWNER,
        is_active=True,
    )


# 確認 Migration 版本
def test_migration_revision(upgraded_database):

    engine, _ = upgraded_database

    with engine.connect() as connection:

        revision = connection.execute(text("""
            SELECT version_num
            FROM alembic_version
        """)).scalar_one()

    assert revision == NEW_REVISION


# 驗證三種器材狀態的初始化
@pytest.mark.parametrize(
    "unit_id,status,cycle,has_start_time",
    [
        (1, "available", 0, False),
        (2, "maintenance", 1, True),
        (3, "retired", 0, False),
    ],
)
def test_legacy_unit_initialization(
    upgraded_database,
    unit_id,
    status,
    cycle,
    has_start_time,
):

    engine, _ = upgraded_database

    with engine.connect() as connection:

        row = connection.execute(
            text("""
                SELECT
                    unit_status,
                    maintenance_cycle,
                    maintenance_started_at
                FROM equipment_units
                WHERE unit_id = :unit_id
            """),
            {"unit_id": unit_id},
        ).one()

    assert row.unit_status == status

    assert row.maintenance_cycle == cycle

    assert (
        row.maintenance_started_at is not None
    ) == has_start_time


# 舊檢查紀錄必須完整保留
def test_legacy_inspection_preserved(
    upgraded_database,
):

    engine, _ = upgraded_database

    with engine.connect() as connection:

        row = connection.execute(text("""
            SELECT *
            FROM inspections
            WHERE inspection_id = 1
        """)).mappings().one()

    assert row["unit_id"] == 2
    assert row["rental_id"] == 1
    assert row["inspector_id"] == 1

    assert row["inspection_result"] == "passed"

    assert row["damage_level"] == 0

    assert row["notes"] == "Legacy inspection"

    assert row["usage_days_since_service"] == 2

    assert row["maintenance_cycle"] is None


# 驗證原有資料表筆數
@pytest.mark.parametrize(
    "table_name,expected_count",
    [
        ("roles", 1),
        ("users", 1),
        ("equipment", 1),
        ("equipment_units", 3),
        ("bookings", 1),
        ("rentals", 1),
        ("rental_events", 1),
        ("payments", 1),
        ("inspections", 1),
        ("alerts", 1),
    ],
)
def test_legacy_record_counts(
    upgraded_database,
    table_name,
    expected_count,
):

    engine, _ = upgraded_database

    from sqlalchemy import Table, MetaData, select, func

    table = Table(
        table_name,
        MetaData(),
        autoload_with=engine,
    )

    with engine.connect() as connection:

        count = connection.execute(
            select(func.count())
            .select_from(table)
        ).scalar_one()

    assert count == expected_count


# 驗證原有使用者身分
def test_legacy_user_identity_preserved(
    upgraded_database,
):

    engine, _ = upgraded_database

    with engine.connect() as connection:

        row = connection.execute(text("""
            SELECT
                external_user_id,
                username,
                password_hash,
                role_id,
                is_active
            FROM users
            WHERE id = 1
        """)).one()

    assert row.username == "legacy_owner"
    assert row.password_hash is None
    assert row.role_id == 1
    assert row.is_active == 1


# 驗證原有租借資料
def test_legacy_rental_preserved(
    upgraded_database,
):

    engine, _ = upgraded_database

    with engine.connect() as connection:

        row = connection.execute(text("""
            SELECT
                booking_id,
                unit_id,
                daily_rate_at_booking,
                rental_days,
                rental_amount,
                status
            FROM rentals
            WHERE rental_id = 1
        """)).one()

    assert tuple(row) == (
        1,
        2,
        600,
        2,
        1200,
        "returned",
    )


# 驗證原有付款資料
def test_legacy_payment_preserved(
    upgraded_database,
):

    engine, _ = upgraded_database

    with engine.connect() as connection:

        row = connection.execute(text("""
            SELECT
                booking_id,
                merchant_trade_no,
                provider_trade_no,
                amount,
                status
            FROM payments
            WHERE payment_id = 1
        """)).one()

    assert tuple(row) == (
        1,
        "LEGACY-MERCHANT-001",
        "LEGACY-PROVIDER-001",
        1200,
        "paid",
    )


# 驗證原有異常警示
def test_legacy_alert_preserved(
    upgraded_database,
):

    engine, _ = upgraded_database

    with engine.connect() as connection:

        row = connection.execute(text("""
            SELECT
                unit_id,
                rental_id,
                alert_type,
                severity,
                status,
                message
            FROM alerts
            WHERE alert_id = 1
        """)).one()

    assert tuple(row) == (
        2,
        1,
        "damage",
        "high",
        "resolved",
        "Legacy damage alert",
    )


# 驗證外鍵完整性
def test_foreign_key_integrity(
    upgraded_database,
):

    engine, _ = upgraded_database

    with engine.connect() as connection:

        enabled = connection.execute(
            text("PRAGMA foreign_keys")
        ).scalar_one()

        violations = connection.execute(
            text("PRAGMA foreign_key_check")
        ).all()

    assert enabled == 1

    assert violations == []


# 驗證 SQLite 資料庫完整性
def test_database_integrity(
    upgraded_database,
):

    engine, _ = upgraded_database

    with engine.connect() as connection:

        result = connection.execute(
            text("PRAGMA integrity_check")
        ).scalar_one()

    assert result == "ok"


# 驗證新版 Model 與資料庫一致
def test_alembic_schema_consistency(
    upgraded_database,
):

    _, config = upgraded_database

    # Schema comparison must target the current head, not historical 0005.
    command.upgrade(config, "head")
    command.check(config)


# 驗證維護週期不能是負數
def test_negative_unit_cycle_rejected(
    upgraded_database,
):

    engine, _ = upgraded_database

    with pytest.raises(IntegrityError):

        with engine.begin() as connection:

            connection.execute(text("""
                UPDATE equipment_units
                SET maintenance_cycle = -1
                WHERE unit_id = 1
            """))


# 新檢查週期不能為 0 或負數
@pytest.mark.parametrize("cycle", [0, -1])
def test_invalid_inspection_cycle_rejected(
    upgraded_database,
    cycle,
):

    engine, _ = upgraded_database

    with pytest.raises(IntegrityError):

        with engine.begin() as connection:

            connection.execute(
                text("""
                    UPDATE inspections
                    SET maintenance_cycle = :cycle
                    WHERE inspection_id = 1
                """),
                {"cycle": cycle},
            )


# 舊檢查紀錄不能恢復出租
@pytest.mark.security
def test_legacy_inspection_cannot_release(
    upgraded_database,
):

    engine, config = upgraded_database
    command.upgrade(config, "head")

    with Session(engine) as db:

        with pytest.raises(
            MaintenanceServiceError
        ) as error:

            release_equipment_unit(
                db,
                make_owner(),
                2,
            )

    assert error.value.status_code == 409

    assert error.value.error_code == (
        "inspection_cycle_mismatch"
    )


# 升級後重新檢查即可恢復出租
def test_new_inspection_after_migration(
    upgraded_database,
    monkeypatch,
):

    from datetime import datetime, timedelta

    from app.services import availability_service

    engine, config = upgraded_database
    command.upgrade(config, "head")

    # 讓新檢查時間確實晚於舊紀錄
    # 及 Migration 建立的維護開始時間
    with engine.connect() as connection:

        started_at = connection.execute(text("""
            SELECT maintenance_started_at
            FROM equipment_units
            WHERE unit_id = 2
        """)).scalar_one()

    test_now = max(
        datetime.fromisoformat(started_at),
        datetime(2029, 12, 3, 1, 0),
    ) + timedelta(seconds=1)

    monkeypatch.setattr(
        availability_service,
        "utc_now",
        lambda: test_now,
    )

    # Only accounts with a password can sign in and inspect.
    with engine.begin() as connection:
        connection.execute(text("UPDATE users SET password_hash = 'test-only' WHERE id = 1"))

    with Session(engine) as db:

        inspection = create_inspection(
            db,
            make_owner(),
            2,
            InspectionCreate(
                inspection_result="passed",
                damage_level=0,
                rental_id=1,
            ),
        )

    assert inspection.maintenance_cycle == 1

    with Session(engine) as db:

        result = release_equipment_unit(
            db,
            make_owner(),
            2,
        )

    assert result.unit_status == "available"

    with engine.connect() as connection:

        rows = connection.execute(text("""
            SELECT maintenance_cycle
            FROM inspections
            WHERE unit_id = 2
            ORDER BY inspection_id
        """)).scalars().all()

    assert rows == [None, 1]


# 防止降級造成維護週期資料遺失
def test_downgrade_protects_history(
    upgraded_database,
):

    engine, config = upgraded_database

    with pytest.raises(
        RuntimeError,
        match="maintenance cycle history would be lost",
    ):

        command.downgrade(
            config,
            OLD_REVISION,
        )

    with engine.connect() as connection:

        revision = connection.execute(text("""
            SELECT version_num
            FROM alembic_version
        """)).scalar_one()

        cycle = connection.execute(text("""
            SELECT maintenance_cycle
            FROM equipment_units
            WHERE unit_id = 2
        """)).scalar_one()

        violations = connection.execute(
            text("PRAGMA foreign_key_check")
        ).all()

    assert revision == NEW_REVISION

    assert cycle == 1

    assert violations == []


# 驗證空資料庫可以安全升降級

def test_empty_database_round_trip(
    tmp_path,
    monkeypatch,
):

    database_url = (
        f"sqlite:///{tmp_path / 'empty.db'}"
    )

    monkeypatch.setenv(
        "DATABASE_URL",
        database_url,
    )

    engine = make_engine(database_url)

    monkeypatch.setattr(
        database,
        "engine",
        engine,
    )

    config = make_alembic_config()

    config.set_main_option(
        "sqlalchemy.url",
        database_url,
    )

    try:

        # 升級至 0005
        command.upgrade(config, NEW_REVISION)

        with engine.connect() as connection:

            revision = connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one()

            assert revision == NEW_REVISION

        # 降級至 0004
        command.downgrade(config, OLD_REVISION)

        with engine.connect() as connection:

            revision = connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one()

            assert revision == OLD_REVISION

        # 再次升級至 0005，接著升級至目前 head
        command.upgrade(config, NEW_REVISION)
        command.upgrade(config, "head")

        command.check(config)

        with engine.connect() as connection:

            revision = connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one()

            integrity = connection.execute(
                text("PRAGMA integrity_check")
            ).scalar_one()

            violations = connection.execute(
                text("PRAGMA foreign_key_check")
            ).all()

        assert revision == "0016_remove_external_user_identity"
        assert integrity == "ok"
        assert violations == []

    finally:

        engine.dispose()


def test_hourly_migration_preserves_legacy_amounts(legacy_database):
    engine, config = legacy_database
    command.upgrade(config, "0006_maintenance_records")
    # Legacy 25-hour order was billed for two days; migration must not reprice it.
    with engine.begin() as c:
        c.execute(text("UPDATE rentals SET end_at='2029-12-02 01:00:00' WHERE rental_id=1"))
    command.upgrade(config, "head")
    command.check(config)
    with engine.connect() as c:
        assert c.execute(text(
            "SELECT rental_days, rental_hours, rental_amount, daily_rate_at_booking FROM rentals"
        )).one() == (2, None, 1200, 600)
        assert c.scalar(text("SELECT total_amount FROM bookings")) == 1200
        assert c.scalar(text("SELECT amount FROM payments")) == 1200
        assert c.exec_driver_sql("PRAGMA foreign_key_check").all() == []
    with pytest.raises(IntegrityError), engine.begin() as c:
        c.execute(text("UPDATE rentals SET rental_hours=0 WHERE rental_id=1"))
    command.downgrade(config, "0006_maintenance_records")
    command.upgrade(config, "head")
    with engine.begin() as c:
        c.execute(text("UPDATE rentals SET rental_hours=25 WHERE rental_id=1"))
    with pytest.raises(RuntimeError, match="hourly rental history exists"):
        command.downgrade(config, "0006_maintenance_records")
    with engine.connect() as c:
        assert c.scalar(text("SELECT rental_hours FROM rentals")) == 25
        assert c.scalar(text("SELECT version_num FROM alembic_version")) == "0016_remove_external_user_identity"
        assert c.exec_driver_sql("PRAGMA integrity_check").scalar_one() == "ok"


def test_unlist_empty_equipment_migration_preserves_stocked_models(legacy_database):
    engine, config = legacy_database
    command.upgrade(config, "0011_equipment_photo")
    with engine.begin() as connection:
        connection.execute(text("""
            INSERT INTO equipment (equipment_id, name, category, daily_rate, description, is_listed)
            VALUES (901, 'Empty', 'Camera', 100, '', TRUE),
                   (902, 'Stocked', 'Camera', 100, '', TRUE),
                   (903, 'Hidden', 'Camera', 100, '', FALSE)
        """))
        connection.execute(text("""
            INSERT INTO equipment_units (equipment_id, asset_tag)
            VALUES (902, 'TEST-STOCKED'), (903, 'TEST-HIDDEN')
        """))

    command.upgrade(config, "head")
    with engine.connect() as connection:
        assert connection.execute(text("""
            SELECT equipment_id, is_listed FROM equipment
            WHERE equipment_id BETWEEN 901 AND 903
            ORDER BY equipment_id
        """)).all() == [(901, 0), (902, 1), (903, 0)]


def test_model_policy_migration_copies_thresholds_to_existing_models(legacy_database):
    engine, config = legacy_database
    command.upgrade(config, "0012_unlist_empty_equipment")
    with engine.begin() as connection:
        connection.execute(text("""
            INSERT INTO equipment (equipment_id, name, category, daily_rate, description, is_listed)
            SELECT 901, 'Second model', category, 100, '', FALSE FROM equipment WHERE equipment_id = 1
        """))
        connection.execute(text("""
            INSERT INTO maintenance_policies (category, calendar_days, usage_days, updated_by, updated_at)
            SELECT category, 45, 12, (SELECT min(id) FROM users), '2029-12-01 00:00:00'
            FROM equipment WHERE equipment_id = 1
        """))

    command.upgrade(config, "head")
    with engine.connect() as connection:
        assert connection.execute(text("""
            SELECT equipment_id, calendar_days, usage_days FROM equipment_maintenance_policies
            ORDER BY equipment_id
        """)).all() == [(1, 45, 12), (901, 45, 12)]
