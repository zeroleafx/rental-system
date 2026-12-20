"""Local development only. Read the current code from the backend terminal."""
import os
import tempfile
import time
from pathlib import Path

from sqlalchemy import func, select

from app.database import SessionLocal
from app.models import PasswordResetToken, User


def deliver(directory: Path, token_hash: str, code: str):
    for entry in directory.iterdir():
        try:
            if entry.stat().st_mtime <= time.time() - 900:
                entry.unlink(missing_ok=True)
        except FileNotFoundError:
            continue
    with (directory / token_hash).open("x", encoding="ascii") as output:
        output.write(code)


def read_code(email: str):
    with SessionLocal() as db:
        digest = db.scalar(select(PasswordResetToken.token_hash).join(User).where(
            func.lower(User.email) == email.strip().casefold(),
            PasswordResetToken.used_at.is_(None),
            PasswordResetToken.expires_at > int(time.time()),
            User.is_active.is_(True),
        ))
    if digest:
        for directory in Path(tempfile.gettempdir()).glob("rental-reset-*"):
            path = directory / digest
            if directory.is_symlink() or directory.stat().st_uid != os.getuid():
                continue
            if path.is_file() and not path.is_symlink():
                return path.read_text(encoding="ascii")
    return "沒有有效的驗證碼，請重新申請。"


if __name__ == "__main__":
    print(read_code(input("Email: ")))
