"""Exercise the old head -> candidate head transition in a disposable SQLite DB."""
import sqlite3
import subprocess
import sys
import warnings
from pathlib import Path

from alembic.script import ScriptDirectory


def single_head(directory):
    with warnings.catch_warnings():
        warnings.simplefilter("error", UserWarning)
        scripts = ScriptDirectory(str(directory))
        heads = scripts.get_heads()
        if len(heads) != 1:
            raise RuntimeError(f"Expected one Alembic head, got {heads}. Merge migration branches.")
        list(scripts.walk_revisions())
        return heads[0]


def upgrade(target):
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", target], check=True)


def check(tmp):
    previous = tmp / "backend/migrations"
    head = single_head("migrations")
    if not previous.exists():
        print("No base snapshot. Checking clean initialization.")
        upgrade("head")
        return

    old = single_head(previous)
    print(f"Checking migration from {old} to {head}", flush=True)
    # Existing scripts are byte-for-byte unchanged by the history guard.
    upgrade(old)
    with sqlite3.connect(tmp / "upgrade.db") as db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("INSERT INTO roles (id, name) VALUES (900, 'ci_role')")
        db.execute("INSERT INTO users (id, username, password_hash, role_id) "
                   "VALUES (900, 'ci_user', 'test-only', 900)")
        db.execute("INSERT INTO orders (order_number, created_by) VALUES ('CI-900', 900)")
        db.commit()
        upgrade("head")
        upgrade("head")
        rows = db.execute(
            "SELECT users.username, orders.order_number FROM users "
            "JOIN orders ON users.id = orders.created_by WHERE users.id = 900"
        ).fetchall()
        if rows != [("ci_user", "CI-900")]:
            raise RuntimeError("Migration lost the test user, order or their relationship")
        if db.execute("SELECT version_num FROM alembic_version").fetchall() != [(head,)]:
            raise RuntimeError("Migration did not reach the expected head")
        if db.execute("PRAGMA foreign_key_check").fetchall():
            raise RuntimeError("Foreign key violations after upgrade")


if __name__ == "__main__":
    check(Path(sys.argv[1]))
