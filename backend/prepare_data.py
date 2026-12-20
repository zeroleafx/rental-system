"""Restrict only the SQLite volume and its known files before dropping privileges."""
import os
import pwd
import stat
from pathlib import Path

account = pwd.getpwnam("rental")
directory = Path("/data")


def restrict(path, mode, expected):
    info = path.lstat()
    if not expected(info.st_mode):
        raise RuntimeError(f"Unexpected file type: {path}")
    os.chmod(path, mode)
    os.chown(path, account.pw_uid, account.pw_gid)


restrict(directory, 0o700, stat.S_ISDIR)
for suffix in ("", "-journal", "-wal", "-shm"):
    try:
        restrict(directory / ("orders.db" + suffix), 0o600, stat.S_ISREG)
    except FileNotFoundError:
        continue

if os.getenv("SQLITE_ENCRYPTION") == "true":
    restrict(Path("/keys"), 0o700, stat.S_ISDIR)
    os.umask(0o077)
    os.setgroups([])
    os.setgid(account.pw_gid)
    os.setuid(account.pw_uid)
    from app.cipher_store import initialize

    initialize(Path("/source/orders.db"), directory / "orders.db")
