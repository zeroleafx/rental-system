"""Recognize the retired account/support merge only by exact schema equality."""

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine

LEGACY = "0017_merge_account_support_heads"
BEFORE_ACTIVITY = "0016_remove_external_user_identity"
WITH_ACTIVITY = "0017_session_activity"


def canonical_sql(sql):
    # SQLite batch rebuilds can reorder independent table constraints.
    if not sql.startswith("CREATE TABLE"):
        return sql
    fixed, constraints = [], []
    for line in sql.splitlines():
        if line.lstrip().startswith(("CONSTRAINT ", "FOREIGN KEY", "CHECK (", "UNIQUE (")):
            constraints.append(line.rstrip().removesuffix(","))
        else:
            fixed.append(line)
    return fixed, sorted(constraints)


def schema(connection):
    # Include constraints, expression indexes, triggers and views.
    rows = connection.exec_driver_sql(
        "SELECT type || ':' || name, sql FROM sqlite_master "
        "WHERE name NOT GLOB 'sqlite_*' AND name != 'alembic_version'"
    )
    return {name: canonical_sql(sql) for name, sql in rows}


def reconcile_merge(connection, script):
    if MigrationContext.configure(connection).get_current_heads() != (LEGACY,):
        return

    actual = schema(connection)
    # Replay only the pinned historical migrations, without copying user data.
    reference = create_engine("sqlite://")
    try:
        with reference.begin() as temp:
            with Operations.context(MigrationContext.configure(temp)):
                for step in reversed(list(script.iterate_revisions(WITH_ACTIVITY, 'base'))):
                    step.module.upgrade()
                    if step.revision in (BEFORE_ACTIVITY, WITH_ACTIVITY) and schema(temp) == actual:
                        connection.exec_driver_sql(
                            "UPDATE alembic_version SET version_num = ? WHERE version_num = ?",
                            (step.revision, LEGACY),
                        )
                        return
    finally:
        reference.dispose()

    raise RuntimeError(
        "Legacy account/support schema mismatch. Migration stopped without changes. "
        "Keep the original database and key for review."
    )
