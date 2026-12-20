
from alembic import context
from migrations.legacy_merge import reconcile_merge

from app.database import Base, engine
from app import models  # noqa: F401


def run_migrations_offline():
    context.configure(
        url=engine.url,
        target_metadata=Base.metadata,
        literal_binds=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_sqlite_migrations(connection):

    # 必須在實際交易開始前停用外鍵檢查
    connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
    connection.commit()

    try:
        foreign_keys = connection.exec_driver_sql(
            "PRAGMA foreign_keys"
        ).scalar_one()

        connection.commit()

        if foreign_keys != 0:
            raise RuntimeError(
                "Unable to disable SQLite foreign keys for migration."
            )

        # 明確建立 SQLite 交易
        connection.exec_driver_sql("BEGIN IMMEDIATE")

        context.configure(
            connection=connection,
            target_metadata=Base.metadata,
            render_as_batch=True,
            transactional_ddl=True,
        )

        if context.get_context().opts.get("destination_rev") == "head":
            reconcile_merge(connection, context.script)

        with context.begin_transaction():
            context.run_migrations()

        # 提交前確認所有外鍵關係仍然有效
        violations = connection.exec_driver_sql(
            "PRAGMA foreign_key_check"
        ).fetchall()

        if violations:
            raise RuntimeError(
                f"Foreign key violations after migration: {violations}"
            )

        connection.commit()

    except Exception:
        connection.rollback()
        raise

    finally:
        if connection.in_transaction():
            connection.rollback()

        # Migration 結束後恢復外鍵檢查
        connection.exec_driver_sql("PRAGMA foreign_keys=ON")
        connection.commit()

        foreign_keys = connection.exec_driver_sql(
            "PRAGMA foreign_keys"
        ).scalar_one()

        connection.commit()

        if foreign_keys != 1:
            connection.invalidate()
            raise RuntimeError(
                "Unable to restore SQLite foreign key checks."
            )


def run_migrations_online():

    with engine.connect() as connection:

        if connection.dialect.name == "sqlite":
            run_sqlite_migrations(connection)

        else:
            context.configure(
                connection=connection,
                target_metadata=Base.metadata,
                render_as_batch=True,
            )

            with context.begin_transaction():
                context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
