"""Migration compatibility for both independently deployed schema histories."""

from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError

from app import database
from app.database import make_engine

AUTH_HEAD = "0003_auth"
RENTAL_HEAD = "0007_hourly_rental_pricing"
MERGED_HEAD = "0014_support_chat"
BACKEND_DIR = Path(__file__).resolve().parents[1]


@pytest.fixture
def migration_db(tmp_path, monkeypatch):
    engine = make_engine(f"sqlite:///{tmp_path / 'isolated.db'}")
    monkeypatch.setattr(database, "engine", engine)
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    try:
        yield engine, config
    finally:
        engine.dispose()


def assert_merged(engine, config):
    assert ScriptDirectory.from_config(config).get_heads() == [MERGED_HEAD]
    command.check(config)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT version_num FROM alembic_version")).all() == [(MERGED_HEAD,)]
        assert conn.exec_driver_sql("PRAGMA integrity_check").scalar_one() == "ok"
        assert conn.exec_driver_sql("PRAGMA foreign_key_check").all() == []
        assert conn.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1
        # Only support chat is granted by default (0014), and only to local admins.
        assert conn.execute(text(
            "SELECT user_id, permission_key FROM admin_permissions ORDER BY user_id"
        )).all() == conn.execute(text(
            "SELECT users.id, 'handle_support' FROM users JOIN roles ON roles.id = users.role_id "
            "WHERE lower(roles.name) = 'admin' AND users.external_user_id IS NULL ORDER BY users.id"
        )).all()


def test_upgrade_from_upstream_auth_preserves_users_sessions_and_orders(migration_db):
    engine, config = migration_db
    command.upgrade(config, AUTH_HEAD)
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO roles (id, name) VALUES (11, 'admin'), (12, 'customer')"))
        conn.execute(text(
            "INSERT INTO users (id, username, password_hash, role_id, is_active) VALUES "
            "(42, 'local_admin', 'test-only-digest', 11, 1), "
            "(43, 'local_customer', 'test-only-digest', 12, 0)"
        ))
        conn.execute(text("INSERT INTO orders (id, order_number, created_by) VALUES (50, 'O-50', 42)"))
        conn.execute(text("INSERT INTO auth_sessions (token_hash, user_id, expires_at) VALUES (:digest, 42, 2000000000)"),
                     {"digest": "a" * 64})
    command.upgrade(config, "head")
    assert_merged(engine, config)
    with engine.connect() as conn:
        assert conn.execute(text(
            "SELECT id, username, password_hash, role_id, is_active, external_user_id FROM users ORDER BY id"
        )).all() == [(42, "local_admin", "test-only-digest", 11, 1, None),
                     (43, "local_customer", "test-only-digest", 12, 0, None)]
        assert conn.execute(text("SELECT id, name FROM roles ORDER BY id")).all() == [(11, "admin"), (12, "customer")]
        assert conn.execute(text("SELECT token_hash, user_id, expires_at FROM auth_sessions")).all() == [
            ("a" * 64, 42, 2000000000)]
        assert conn.scalar(text("SELECT created_by FROM orders WHERE id=50")) == 42
        assert "ix_auth_sessions_expires_at" in {i["name"] for i in inspect(conn).get_indexes("auth_sessions")}


def test_upgrade_from_rental_preserves_hourly_history_and_external_id(migration_db):
    engine, config = migration_db
    command.upgrade(config, RENTAL_HEAD)
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO roles (id, name) VALUES (1, 'Customer')"))
        conn.execute(text(
            "INSERT INTO users (id, username, external_user_id, role_id) VALUES (42, 'old_customer', 'external-42', 1)"
        ))
        conn.execute(text("INSERT INTO equipment (equipment_id, name, category, daily_rate, description) "
                          "VALUES (1, 'Test camera', 'Camera', 2400, '')"))
        conn.execute(text("INSERT INTO equipment_units (unit_id, equipment_id, asset_tag) VALUES (1, 1, 'C1')"))
        conn.execute(text("INSERT INTO bookings (booking_id, booking_number, user_id, total_amount, status) "
                          "VALUES (1, 'B1', 42, 200, 'confirmed')"))
        conn.execute(text(
            "INSERT INTO rentals (rental_id, booking_id, unit_id, daily_rate_at_booking, start_at, end_at, "
            "rental_days, rental_hours, rental_amount, status) "
            "VALUES (1, 1, 1, 2400, '2030-01-01 01:00:00', '2030-01-01 03:00:00', 1, 2, 200, 'confirmed')"
        ))
    command.upgrade(config, "head")
    assert_merged(engine, config)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT id, external_user_id, password_hash FROM users")).all() == [(42, "external-42", None)]
        assert conn.execute(text("SELECT user_id, total_amount FROM bookings")).all() == [(42, 200)]
        assert conn.execute(text("SELECT rental_hours, rental_amount, daily_rate_at_booking FROM rentals")).all() == [(2, 200, 2400)]
        assert conn.scalar(text("SELECT COUNT(*) FROM auth_sessions")) == 0


def test_upgrade_from_two_heads(migration_db):
    engine, config = migration_db
    command.upgrade(config, AUTH_HEAD)
    command.upgrade(config, RENTAL_HEAD)
    with engine.connect() as conn:
        assert set(conn.scalars(text("SELECT version_num FROM alembic_version"))) == {AUTH_HEAD, RENTAL_HEAD}
    command.upgrade(config, "head")
    assert_merged(engine, config)


def test_permission_constraints_and_downgrade_guard(migration_db):
    engine, config = migration_db
    command.upgrade(config, "head")
    assert_merged(engine, config)
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO roles (id, name) VALUES (1, 'Admin')"))
        conn.execute(text("INSERT INTO users (id, username, role_id) VALUES (42, 'test_admin', 1)"))
        conn.execute(text("INSERT INTO admin_permissions VALUES (42, 'view_rentals')"))
    for statement in (
        "INSERT INTO admin_permissions VALUES (42, 'view_rentals')",
        "INSERT INTO admin_permissions VALUES (999, 'view_rentals')",
    ):
        with pytest.raises(IntegrityError), engine.begin() as conn:
            conn.execute(text(statement))
    with pytest.raises(RuntimeError, match="explicit administrator grants exist"):
        command.downgrade(config, "0008_auth_merge")
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT version_num FROM alembic_version")) == MERGED_HEAD
        assert conn.scalar(text("SELECT COUNT(*) FROM admin_permissions")) == 1
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO auth_sessions VALUES (:digest, 42, 2000000000)"), {"digest": "a" * 64})
        conn.execute(text("DELETE FROM users WHERE id=42"))
        assert conn.scalar(text("SELECT COUNT(*) FROM admin_permissions")) == 0
        assert conn.scalar(text("SELECT COUNT(*) FROM auth_sessions")) == 0
    command.downgrade(config, "0008_auth_merge")
    command.upgrade(config, "head")
    assert_merged(engine, config)


def test_inspection_key_migration_preserves_old_rows_and_downgrade_guard(migration_db):
    engine, config = migration_db
    command.upgrade(config, "0009_admin_permissions")
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO roles (id, name) VALUES (1, 'Owner')"))
        conn.execute(text("INSERT INTO users (id, username, role_id) VALUES (1, 'test_owner', 1)"))
        conn.execute(text("INSERT INTO equipment (equipment_id, name, category, daily_rate, description) "
                          "VALUES (1, 'Camera', 'Camera', 1200, '')"))
        conn.execute(text("INSERT INTO equipment_units (unit_id, equipment_id, asset_tag) VALUES (1, 1, 'CAM')"))
        conn.execute(text("INSERT INTO inspections (inspection_id, unit_id, inspector_id, inspected_at, "
                          "damage_level, inspection_result) VALUES "
                          "(1, 1, 1, '2026-01-01 00:00:00', 0, 'passed'), "
                          "(2, 1, 1, '2026-01-02 00:00:00', 1, 'passed')"))
    command.upgrade(config, "head")
    assert_merged(engine, config)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT inspection_id, damage_level, request_key FROM inspections ORDER BY inspection_id")).all() == [
            (1, 0, None), (2, 1, None)]
    command.downgrade(config, "0009_admin_permissions")
    command.upgrade(config, "head")
    duplicate_key = str(uuid4())
    with engine.begin() as conn:
        conn.execute(text("UPDATE inspections SET request_key=:request_key WHERE inspection_id=1"),
                     {"request_key": duplicate_key})
    with pytest.raises(IntegrityError), engine.begin() as conn:
        conn.execute(text("UPDATE inspections SET request_key=:request_key WHERE inspection_id=2"),
                     {"request_key": duplicate_key})
    with pytest.raises(RuntimeError, match="inspection request keys exist"):
        command.downgrade(config, "0009_admin_permissions")
    assert_merged(engine, config)
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT COUNT(*) FROM inspections WHERE request_key IS NOT NULL")) == 1


def test_support_permission_is_granted_to_existing_local_admins_only(migration_db):
    engine, config = migration_db
    command.upgrade(config, "0013_equipment_model_policies")
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO roles (id, name) VALUES (11, 'admin'), (12, 'customer'), (13, 'Owner')"))
        conn.execute(text(
            "INSERT INTO users (id, username, password_hash, external_user_id, role_id, is_active) VALUES "
            "(1, 'a', 'x', NULL, 11, 1), (2, 'b', 'x', NULL, 12, 1), "
            "(3, 'c', 'x', NULL, 13, 1), (4, 'd', NULL, 'ext', 11, 1)"
        ))
        conn.execute(text("INSERT INTO admin_permissions VALUES (1, 'view_rentals')"))
    command.upgrade(config, "head")
    with engine.connect() as conn:
        assert conn.execute(text(
            "SELECT user_id, permission_key FROM admin_permissions ORDER BY permission_key"
        )).all() == [(1, "handle_support"), (1, "view_rentals")]
    command.downgrade(config, "0013_equipment_model_policies")
    with engine.connect() as conn:
        assert conn.execute(text("SELECT user_id, permission_key FROM admin_permissions")).all() == [(1, "view_rentals")]
