import os

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, sessionmaker


class Base(DeclarativeBase):
    pass


def make_engine(url, *, encrypted=False):
    options = {}
    if encrypted:
        from app.cipher_store import cipher, read_key, unlock

        key = read_key()
        options["module"] = cipher
    engine = create_engine(
        url, **options, connect_args={"check_same_thread": False} if url.startswith("sqlite:") else {}
    )
    if encrypted:
        @event.listens_for(engine, "connect", insert=True)
        def unlock_database(connection, _):
            unlock(connection, key)

    if engine.dialect.name == "sqlite":
        @event.listens_for(engine, "connect")
        def enable_foreign_keys(connection, _):
            cursor = connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA trusted_schema=OFF")
            cursor.execute("PRAGMA secure_delete=ON")
            cursor.close()
    return engine


engine = make_engine(
    os.getenv("DATABASE_URL", "sqlite:///./orders.db"),
    encrypted=os.getenv("SQLITE_ENCRYPTION") == "true",
)
SessionLocal = sessionmaker(bind=engine)


def get_db():
    with SessionLocal() as session:
        yield session
