"""Opt-in local FastAPI account/session primitives, adapted from upstream PR #7."""

import base64
import hashlib
import os
import re
import secrets
import time
from threading import BoundedSemaphore
from urllib.parse import urlsplit

from fastapi import Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.schemas import UserRole
from app.models import AdminPermission, AuthSession, Role, User

COOKIE_NAME = "rental_session"
SESSION_SECONDS = 8 * 60 * 60
SESSION_PATTERN = re.compile(r"[A-Za-z0-9_-]{43}")
SCRYPT_PATTERN = re.compile(r"scrypt\$([0-9a-f]{32})\$([0-9a-f]{128})")
PBKDF2_PATTERN = re.compile(r"pbkdf2_sha256\$([1-9][0-9]{0,6})\$([A-Za-z0-9]{1,64})\$([A-Za-z0-9+/]{43}=)")
ROLE_NAMES = {
    "customer": UserRole.CUSTOMER, "Customer": UserRole.CUSTOMER,
    "admin": UserRole.ADMIN, "Admin": UserRole.ADMIN,
    "Owner": UserRole.OWNER,
}
# The upstream scrypt parameters use about 128 MiB per operation.
# Bound simultaneous work within each application process.
_PASSWORD_SLOTS = BoundedSemaphore(2)


class LocalAuthUnavailable(Exception):
    pass


def local_mode():
    return os.getenv("RENTAL_AUTH_MODE", "django") == "local"


def configured_origin():
    """Only explicit HTTPS origins or loopback HTTP development origins."""
    if not local_mode():
        raise LocalAuthUnavailable()
    value = os.getenv("RENTAL_BROWSER_ORIGIN", "")
    try:
        origin = urlsplit(value)
        if (not origin.hostname or origin.username or origin.password or origin.path
                or origin.query or origin.fragment or value != f"{origin.scheme}://{origin.netloc}"
                or origin.scheme not in ("http", "https")
                or (origin.scheme == "http" and origin.hostname not in ("localhost", "127.0.0.1", "::1"))):
            raise LocalAuthUnavailable()
        _ = origin.port
    except ValueError as exc:
        raise LocalAuthUnavailable() from exc
    return value


def matches_browser_origin(configured: str, supplied: list[str]) -> bool:
    if supplied == [configured]:
        return True
    origin = urlsplit(configured)
    # Only the usual development host aliases on the configured HTTP port.
    loopback_hosts = {"localhost", "127.0.0.1"}
    if origin.scheme != "http" or origin.hostname not in loopback_hosts:
        return False
    port = f":{origin.port}" if origin.port not in (None, 80) else ""
    return any(supplied == [f"http://{host}{port}"] for host in loopback_hosts)


def password_digest(password: str, salt: bytes) -> str:
    return hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=2**17, r=8, p=1, maxmem=256 * 1024**2
    ).hex()


def _password_work(operation):
    if not _PASSWORD_SLOTS.acquire(blocking=False):
        raise LocalAuthUnavailable()
    try:
        return operation()
    except (ValueError, UnicodeError, MemoryError) as exc:
        raise LocalAuthUnavailable() from exc
    finally:
        _PASSWORD_SLOTS.release()


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return _password_work(lambda: f"scrypt${salt.hex()}${password_digest(password, salt)}")


def verify_password(password: str, encoded: str | None) -> bool:
    """Never treat NULL, unknown formats or malformed hashes as credentials."""
    upstream = SCRYPT_PATTERN.fullmatch(encoded or "")
    legacy = PBKDF2_PATTERN.fullmatch(encoded or "")

    def check():
        if legacy and 100_000 <= int(legacy[1]) <= 2_000_000:
            digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"),
                                        legacy[2].encode("ascii"), int(legacy[1]))
            return secrets.compare_digest(base64.b64encode(digest).decode("ascii"), legacy[3])
        salt = bytes.fromhex(upstream[1]) if upstream else bytes(16)
        digest = password_digest(password, salt)
        return bool(upstream and secrets.compare_digest(digest, upstream[2]))

    return _password_work(check)


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def request_token(request: Request) -> str | None:
    token = request.cookies.get(COOKIE_NAME)
    return token if token and SESSION_PATTERN.fullmatch(token) else None


def set_session_cookie(response: Response, token: str, max_age: int, origin: str):
    response.set_cookie(
        COOKIE_NAME, token, max_age=max_age, httponly=True, samesite="strict",
        secure=origin.startswith("https://") or os.getenv("AUTH_SECURE_COOKIE", "").lower() == "true",
        path="/",
    )
    response.headers["Cache-Control"] = "no-store"


def session_account(db: Session, request: Request):
    """Return the exact local row and stored role, never an external identity."""
    token = request_token(request)
    if not token:
        return None
    return db.execute(
        select(User, Role.name)
        .join(Role, Role.id == User.role_id)
        .join(AuthSession, AuthSession.user_id == User.id)
        .where(AuthSession.token_hash == token_digest(token),
               AuthSession.expires_at > int(time.time()),
               User.external_user_id.is_(None), User.password_hash.is_not(None))
    ).one_or_none()


# Preserve the existing account service permission groups. Unknown stored keys
# never authorize operations, and secondary grants require the primary grant.
PERMISSION_GROUPS = {
    "view_users": ("toggle_user_active",),
    "view_rentals": ("edit_rentals", "checkout_rentals", "cancel_rentals", "return_rentals"),
    "view_products_inventory": ("manage_equipment", "update_equipment"),
    "view_risks": ("manage_risks",),
    "view_logs": (),
    "handle_support": (),
}
PERMISSION_KEYS = frozenset(PERMISSION_GROUPS) | frozenset(
    child for children in PERMISSION_GROUPS.values() for child in children
)


def effective_grants(grants):
    grants = frozenset(grants) & PERMISSION_KEYS
    return frozenset(
        key for parent, children in PERMISSION_GROUPS.items()
        if parent in grants for key in (parent, *children) if key in grants
    )


def stored_grants(db: Session, user_id: int):
    return frozenset(db.scalars(select(AdminPermission.permission_key)
                              .where(AdminPermission.user_id == user_id)))
