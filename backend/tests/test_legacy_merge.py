from pathlib import Path
from unittest import TestCase, mock

from alembic import command
from alembic.config import Config

from app import database
from migrations.legacy_merge import BEFORE_ACTIVITY, LEGACY, WITH_ACTIVITY


class LegacyMergeTest(TestCase):
    def setUp(self):
        self.engine = database.make_engine("sqlite://")
        self.addCleanup(self.engine.dispose)
        patch = mock.patch.object(database, "engine", self.engine)
        patch.start()
        self.addCleanup(patch.stop)
        self.config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))

    def seed(self, revision):
        command.upgrade(self.config, revision)
        with self.engine.begin() as db:
            db.exec_driver_sql("INSERT INTO roles (id, name) VALUES (900, 'legacy')")
            db.exec_driver_sql("UPDATE alembic_version SET version_num = ?", (LEGACY,))

    def test_upgrade_and_restart(self):
        self.seed(BEFORE_ACTIVITY)
        command.upgrade(self.config, "head")
        command.upgrade(self.config, "head")
        with self.engine.connect() as db:
            self.assertEqual(db.exec_driver_sql("SELECT name FROM roles WHERE id=900").scalar_one(), "legacy")
            db.exec_driver_sql("SELECT last_active_at FROM auth_sessions")

    def test_existing_activity(self):
        self.seed(WITH_ACTIVITY)
        command.upgrade(self.config, "head")
        with self.engine.connect() as db:
            self.assertNotEqual(db.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one(), LEGACY)

    def test_mismatch_keeps_original(self):
        self.seed(BEFORE_ACTIVITY)
        with self.engine.begin() as db:
            db.exec_driver_sql("DROP INDEX uq_users_email_ci")
        with self.assertRaisesRegex(RuntimeError, "schema mismatch"):
            command.upgrade(self.config, "head")
        with self.engine.connect() as db:
            self.assertEqual(db.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one(), LEGACY)
            self.assertEqual(db.exec_driver_sql("SELECT name FROM roles WHERE id=900").scalar_one(), "legacy")
