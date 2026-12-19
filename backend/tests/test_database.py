"""Run inside backend: python -m unittest discover -s /tests -v."""
import os
import subprocess
import tempfile
import unittest

from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError
from app.database import make_engine


class DatabaseTests(unittest.TestCase):
    def test_migrations_and_constraints(self):
        with tempfile.TemporaryDirectory() as directory:
            url = f"sqlite:///{directory}/test.db"
            env = dict(os.environ, DATABASE_URL=url)

            def migrate(*args):
                subprocess.run(["alembic", *args], env=env, check=True, capture_output=True)

            migrate("upgrade", "head")
            migrate("upgrade", "head")
            migrate("check")
            engine = make_engine(url)
            self.assertEqual(set(inspect(engine).get_table_names()), {
                "roles", "users", "products", "orders", "order_items",
                "stock_movements", "anomalies", "equipment", "alembic_version",
                # 遷移完成後，預期資料表中也要有器材目錄的 equipment 表。
                # 少了這張表，這裡的清單比對就會失敗。
                "equipment_units", "bookings", "rentals", "rental_events",
                "inspections", "alerts", "payments",
                "maintenance_records", "maintenance_policies", "equipment_maintenance_policies",
                "support_conversations", "support_messages",
                "auth_sessions", "admin_permissions",
            })
            with engine.begin() as c:
                c.execute(text("INSERT INTO roles (id, name) VALUES (1, 'staff')"))
                c.execute(text("INSERT INTO users (id, username, password_hash, role_id) VALUES (1, 'tester', 'test-only-hash', 1)"))
                c.execute(text("INSERT INTO products (id, sku, name, price_minor) VALUES (1, 'P1', 'Product', 100)"))
                c.execute(text("INSERT INTO orders (id, order_number, created_by) VALUES (1, 'O1', 1)"))
                c.execute(text("INSERT INTO order_items (order_id, product_id, quantity, unit_price_minor) VALUES (1, 1, 2, 100)"))
                c.execute(text("INSERT INTO stock_movements (product_id, quantity_delta, reason) VALUES (1, 10, 'opening'), (1, -2, 'sale')"))
                c.execute(text("INSERT INTO anomalies (rule_code, description, order_id) VALUES ('test', 'Example', 1)"))
                self.assertEqual(c.scalar(text("SELECT SUM(quantity_delta) FROM stock_movements WHERE product_id=1")), 8)

            invalid = [
                "INSERT INTO users (username, password_hash, role_id) VALUES ('other', 'hash', 999)",
                "INSERT INTO products (sku, name, price_minor) VALUES ('P1', 'Duplicate', 0)",
                "INSERT INTO products (sku, name, price_minor) VALUES ('P2', 'Negative', -1)",
                "INSERT INTO order_items (order_id, product_id, quantity, unit_price_minor) VALUES (1, 1, 0, 100)",
                "INSERT INTO stock_movements (product_id, quantity_delta, reason) VALUES (1, 0, 'invalid')",
                "INSERT INTO anomalies (rule_code, description) VALUES ('test', 'No target')",
                "INSERT INTO equipment (name, category, daily_rate, description) VALUES ('Camera', 'Camera', -1, '')",
                # 這筆測試刻意放入負數的器材每日租金。
                # 執行測試時，資料庫應因器材表的租金限制而拒絕寫入。
                "DELETE FROM products WHERE id=1",
            ]
            for statement in invalid:
                with self.subTest(statement=statement):
                    with self.assertRaises(IntegrityError):
                        with engine.begin() as c:
                            c.execute(text(statement))
            engine.dispose()
            migrate("downgrade", "base")
            engine = make_engine(url)
            self.assertEqual(inspect(engine).get_table_names(), ["alembic_version"])
            engine.dispose()
            migrate("upgrade", "head")

def test_identity_migration_preserves_existing_data(tmp_path):

    url = f"sqlite:///{tmp_path / 'migration.db'}"
    env = dict(os.environ, DATABASE_URL=url)

    def migrate(*args):
        subprocess.run(
            ["alembic", *args],
            env=env,
            check=True,
        )

    # 建立 0004 之前的資料庫
    migrate("upgrade", "983829c6c369")

    engine = make_engine(url)

    # 建立舊版本的使用者及相關紀錄
    with engine.begin() as c:

        c.execute(text(
            "INSERT INTO roles (id, name) "
            "VALUES (1, 'Customer')"
        ))

        c.execute(text(
            "INSERT INTO users "
            "(id, username, password_hash, role_id) "
            "VALUES (1, 'old_user', 'test-hash', 1)"
        ))

        c.execute(text(
            "INSERT INTO orders "
            "(id, order_number, created_by) "
            "VALUES (1, 'ORDER-001', 1)"
        ))

        c.execute(text(
            "INSERT INTO bookings "
            "(booking_id, booking_number, user_id, "
            "total_amount, status) "
            "VALUES (1, 'BOOKING-001', 1, 1200, 'confirmed')"
        ))

    engine.dispose()

    # 升級至最新版本
    migrate("upgrade", "head")
    migrate("check")

    engine = make_engine(url)

    with engine.connect() as c:

        user = c.execute(text(
            "SELECT id, username, password_hash, external_user_id "
            "FROM users WHERE id = 1"
        )).one()

        assert user.id == 1
        assert user.username == "old_user"
        assert user.password_hash == "test-hash"
        assert user.external_user_id is None

        assert c.scalar(text(
            "SELECT created_by FROM orders WHERE id = 1"
        )) == 1

        assert c.scalar(text(
            "SELECT user_id FROM bookings WHERE booking_id = 1"
        )) == 1

        assert c.exec_driver_sql(
            "PRAGMA foreign_key_check"
        ).fetchall() == []

        assert c.exec_driver_sql(
            "PRAGMA foreign_keys"
        ).scalar_one() == 1

    engine.dispose()

    # 降級至 0004 之前
    migrate("downgrade", "983829c6c369")

    engine = make_engine(url)

    with engine.connect() as c:

        assert c.scalar(text(
            "SELECT username FROM users WHERE id = 1"
        )) == "old_user"

        assert c.scalar(text(
            "SELECT created_by FROM orders WHERE id = 1"
        )) == 1

        assert c.scalar(text(
            "SELECT user_id FROM bookings WHERE booking_id = 1"
        )) == 1

        assert c.exec_driver_sql(
            "PRAGMA foreign_key_check"
        ).fetchall() == []

    engine.dispose()



def test_identity_downgrade_rejects_passwordless_users(tmp_path):

    for starting_revision in (
        "0004_external_user_identity",
        "head",
    ):

        url = (
            f"sqlite:///{tmp_path / (starting_revision + '.db')}"
        )

        env = dict(os.environ, DATABASE_URL=url)

        # 升級至指定版本
        subprocess.run(
            ["alembic", "upgrade", starting_revision],
            env=env,
            check=True,
        )

        engine = make_engine(url)

        try:

            with engine.begin() as c:

                # 記錄實際的起始 Migration 版本
                original_revision = c.scalar(text(
                    "SELECT version_num FROM alembic_version"
                ))

                assert original_revision is not None

                if starting_revision != "head":
                    assert original_revision == starting_revision

                # 建立使用者角色
                c.execute(text(
                    "INSERT INTO roles (id, name) "
                    "VALUES (1, 'Customer')"
                ))

                # 建立無密碼的外部使用者
                c.execute(text(
                    "INSERT INTO users "
                    "(id, username, external_user_id, "
                    "password_hash, role_id) "
                    "VALUES (1, 'external_user', "
                    "'external-001', NULL, 1)"
                ))

        finally:

            engine.dispose()

        # 嘗試降級至 0004 之前
        result = subprocess.run(
            ["alembic", "downgrade", "983829c6c369"],
            env=env,
            capture_output=True,
            text=True,
        )

        # 降級必須失敗
        assert result.returncode != 0

        # 確認是正確的降級保護機制造成失敗
        assert (
            "Cannot downgrade: users without passwords exist."
            in result.stderr
        )

        engine = make_engine(url)

        try:

            with engine.connect() as c:

                # 確認外部使用者 ID 沒有遺失
                assert c.scalar(text(
                    "SELECT external_user_id "
                    "FROM users WHERE id = 1"
                )) == "external-001"

                # 確認使用者名稱沒有遺失
                assert c.scalar(text(
                    "SELECT username "
                    "FROM users WHERE id = 1"
                )) == "external_user"

                # 確認密碼欄位仍然允許 NULL
                assert c.scalar(text(
                    "SELECT password_hash "
                    "FROM users WHERE id = 1"
                )) is None

                # 確認角色關聯完整保留
                assert c.scalar(text(
                    "SELECT role_id "
                    "FROM users WHERE id = 1"
                )) == 1

                # 確認 Migration 完整回滾
                assert c.scalar(text(
                    "SELECT version_num FROM alembic_version"
                )) == original_revision

                # 確認外鍵檢查正常
                assert c.exec_driver_sql(
                    "PRAGMA foreign_keys"
                ).scalar_one() == 1

                assert c.exec_driver_sql(
                    "PRAGMA foreign_key_check"
                ).fetchall() == []

                # 確認資料庫完整性
                assert c.exec_driver_sql(
                    "PRAGMA integrity_check"
                ).scalar_one() == "ok"

                # 如果原本是 0005，
                # 確認維護週期欄位沒有因降級失敗而消失
                if original_revision in ("0005_maintenance_cycle", "0006_maintenance_records",
                                         "0007_hourly_rental_pricing", "0009_admin_permissions", "0010_inspection_idempotency"):

                    unit_columns = {
                        column["name"]
                        for column in inspect(c).get_columns(
                            "equipment_units"
                        )
                    }

                    inspection_columns = {
                        column["name"]
                        for column in inspect(c).get_columns(
                            "inspections"
                        )
                    }

                    assert "maintenance_cycle" in unit_columns

                    assert "maintenance_started_at" in unit_columns

                    assert "maintenance_cycle" in inspection_columns

        finally:

            engine.dispose()

def test_external_user_id_unique_constraint(tmp_path):

    url = f"sqlite:///{tmp_path / 'unique.db'}"
    env = dict(os.environ, DATABASE_URL=url)

    subprocess.run(
        ["alembic", "upgrade", "head"],
        env=env,
        check=True,
    )

    engine = make_engine(url)

    with engine.begin() as c:

        c.execute(text(
            "INSERT INTO roles (id, name) "
            "VALUES (1, 'Customer')"
        ))

        c.execute(text(
            "INSERT INTO users "
            "(username, external_user_id, role_id) "
            "VALUES ('user01', 'external-001', 1)"
        ))

    with unittest.TestCase().assertRaises(IntegrityError):

        with engine.begin() as c:

            c.execute(text(
                "INSERT INTO users "
                "(username, external_user_id, role_id) "
                "VALUES ('user02', 'external-001', 1)"
            ))

    engine.dispose()


if __name__ == "__main__":
    unittest.main()
