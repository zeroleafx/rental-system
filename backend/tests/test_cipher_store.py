"""Run with the optional SQLCipher driver installed."""
import sqlite3
from contextlib import closing

import pytest

pytest.importorskip("sqlcipher3")
from app import cipher_store


@pytest.mark.security
def test_import_keeps_rows_and_reuses_key(tmp_path):
    source = tmp_path / "original.db"
    target = tmp_path / "encrypted.db"
    key = tmp_path / "orders.key"
    with closing(sqlite3.connect(source)) as db:
        db.executescript("CREATE TABLE items(id INTEGER PRIMARY KEY, name TEXT); INSERT INTO items VALUES(1,'相機');")
    original = source.read_bytes()
    cipher_store.initialize(source, target, key)
    first_key = key.read_bytes()
    assert source.read_bytes() == original
    with closing(sqlite3.connect(target)) as plain:
        with pytest.raises(sqlite3.DatabaseError):
            plain.execute("SELECT * FROM items")
    with closing(cipher_store.cipher.connect(str(target))) as db:
        cipher_store.unlock(db, cipher_store.read_key(key))
        assert db.execute("SELECT name FROM items").fetchone() == ("相機",)
        db.execute("INSERT INTO items VALUES(2, '鏡頭')")
        db.commit()
    cipher_store.initialize(source, target, key)
    assert key.read_bytes() == first_key
    with closing(cipher_store.cipher.connect(str(target))) as db:
        cipher_store.unlock(db, cipher_store.read_key(key))
        assert db.execute("SELECT count(*) FROM items").fetchone() == (2,)
    key.unlink()
    with pytest.raises(RuntimeError, match="key missing"):
        cipher_store.initialize(source, target, key)
    assert not key.exists()


@pytest.mark.security
def test_fresh_cipher_volume_and_missing_data(tmp_path):
    source = tmp_path / "absent.db"
    target = tmp_path / "encrypted.db"
    key = tmp_path / "orders.key"
    cipher_store.initialize(source, target, key)
    assert target.stat().st_size > 0
    target.unlink()
    with pytest.raises(RuntimeError, match="database missing"):
        cipher_store.initialize(source, target, key)
