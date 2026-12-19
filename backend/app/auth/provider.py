from fastapi import Depends, Request
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.auth import local
from app.auth.schemas import AuthenticatedUser, UserRole
from app.database import get_db


class AuthenticationUnavailableError(Exception):
    """The local authentication service is unavailable."""


class AuthenticationOriginError(Exception):
    """Cookie-authenticated write did not originate from the configured browser."""


class AuthenticationRoleError(Exception):
    """Stored role is not recognized."""


class AuthProvider:
    def authenticate(self, request: Request) -> AuthenticatedUser | None:
        raise NotImplementedError


class UnavailableAuthProvider(AuthProvider):
    def authenticate(self, request: Request) -> AuthenticatedUser | None:
        raise AuthenticationUnavailableError("Authentication is unavailable")


class LocalAuthProvider(AuthProvider):
    def __init__(self, db: Session, browser_origin: str):
        self.db = db
        self.browser_origin = browser_origin

    def authenticate(self, request: Request) -> AuthenticatedUser | None:
        if not local.request_token(request):
            return None
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            if not local.matches_browser_origin(self.browser_origin, request.headers.getlist("origin")):
                raise AuthenticationOriginError()
        try:
            with Session(bind=self.db.get_bind()) as auth_db:
                row = local.session_account(auth_db, request)
                if row is None:
                    return None
                account, role_name = row
                role = local.ROLE_NAMES.get(role_name)
                if role is None:
                    raise AuthenticationRoleError()
                permissions = (
                    local.effective_grants(local.stored_grants(auth_db, account.id))
                    if role == UserRole.ADMIN else frozenset()
                )
                return AuthenticatedUser(
                    user_id=account.id, username=account.username, email=account.email,
                    role=role, is_active=account.is_active, permissions=permissions,
                )
        except (SQLAlchemyError, ValueError) as exc:
            raise AuthenticationUnavailableError() from exc


def get_auth_provider(db: Session = Depends(get_db)):
    try:
        return LocalAuthProvider(db, local.configured_origin())
    except local.LocalAuthUnavailable:
        return UnavailableAuthProvider()
