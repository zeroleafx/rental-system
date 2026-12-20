"""First-start SQLCipher import. Only the init service can write the key volume."""
import os
import secrets
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from sqlalchemy import column, select, table
from sqlalchemy.dialects import sqlite
from sqlcipher3 import dbapi2 as cipher

KEY_FILE = Path("/keys/orders.key")


def read_key(path=KEY_FILE):
    raw = path.read_bytes()
    if len(raw) != 32:
        raise RuntimeError("Invalid SQLCipher key file. Restore the matching backup.")
    return "x'" + raw.hex() + "'"


def unlock(connection, key):
    if not connection.execute("PRAGMA cipher_version").fetchone():
        raise RuntimeError("SQLCipher driver required")
    # SQLite PRAGMAs do not accept bind parameters. Only hex from read_key enters this SQL.
    connection.execute(f'PRAGMA key = "{key}"')
    connection.execute("SELECT count(*) FROM sqlite_master").fetchone()


def validate(db):
    if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise RuntimeError("Database integrity check failed")
    if db.execute("PRAGMA foreign_key_check").fetchone():
        raise RuntimeError("Foreign key check failed")


def compare_rows(original, encrypted):
    tables = "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
    names = original.execute(tables).fetchall()
    if not names or names != encrypted.execute(tables).fetchall():
        raise RuntimeError("Missing or unexpected tables during import")
    for (name,) in names:
        columns = original.execute("SELECT name FROM pragma_table_info(?) ORDER BY cid", (name,))
        relation = table(name, *(column(field) for (field,) in columns))
        # Let SQLAlchemy quote identifiers and preserve row multiplicity in the comparison.
        query = str(select(relation).order_by(*relation.c).compile(dialect=sqlite.dialect()))
        left, right = original.execute(query), encrypted.execute(query)
        while True:
            row = left.fetchone()
            if row != right.fetchone():
                raise RuntimeError("Row mismatch during SQLCipher import")
            if row is None:
                break


def initialize(source, target, key_file=KEY_FILE):
    marker = key_file.with_suffix(".ready")
    if marker.exists() and not target.is_file():
        raise RuntimeError("Encrypted database missing. Restore its volume before starting.")
    if not key_file.exists():
        if target.exists() or marker.exists():
            raise RuntimeError("SQLCipher key missing. Restore the matching key volume.")
        with os.fdopen(os.open(key_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as output:
            output.write(secrets.token_bytes(32))
            output.flush()
            os.fsync(output.fileno())
    key = read_key(key_file)
    if target.exists():
        if not target.stat().st_size:
            raise RuntimeError("Encrypted database is empty")
        with closing(cipher.connect(str(target))) as db:
            unlock(db, key)
            validate(db)
    else:
        with TemporaryDirectory(dir=target.parent) as stage:
            candidate = Path(stage) / target.name
            with closing(cipher.connect(str(candidate), uri=True)) as db:
                unlock(db, key)
                db.execute("PRAGMA trusted_schema=OFF")
                if source.exists():
                    db.execute("ATTACH DATABASE ? AS original KEY ''", (source.as_uri() + "?mode=ro",))
                    db.execute("SELECT sqlcipher_export('main', 'original')").fetchone()
                else:
                    db.execute("PRAGMA user_version=0")
                db.commit()
            with closing(cipher.connect(str(candidate))) as db:
                unlock(db, key)
                validate(db)
                if source.exists():
                    with closing(cipher.connect(source.as_uri() + "?mode=ro", uri=True)) as old:
                        validate(old)
                        compare_rows(old, db)
            candidate.chmod(0o600)
            os.link(candidate, target)
    marker.touch(mode=0o600, exist_ok=True)
