
import os
import re
from abc import ABC, abstractmethod
from urllib.parse import urlsplit

import httpx
from pydantic import ValidationError

from fastapi import Depends, Request
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.auth import local
from app.database import get_db

from app.auth.schemas import AuthenticatedUser, UserRole


class AuthenticationUnavailableError(Exception):
    """身分驗證服務尚未啟用或暫時無法使用。"""


class AuthenticationOriginError(Exception):
    """Cookie-authenticated write did not originate from the configured browser."""


class AuthenticationRoleError(Exception):
    """Stored role is not recognized."""


class AuthProvider(ABC):

    @abstractmethod
    def authenticate(
        self,
        request: Request,
    ) -> AuthenticatedUser | None:
        pass


class UnavailableAuthProvider(AuthProvider):

    def authenticate(
        self,
        request: Request,
    ) -> AuthenticatedUser | None:
        raise AuthenticationUnavailableError(
            "身分驗證服務目前無法使用"
        )


SESSION_COOKIE = "rental_account_session"
TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]{32,128}")
SESSION_PATTERN = re.compile(r"[a-z0-9]{32}")
IDENTITY_FIELDS = {"external_user_id", "username", "role", "is_active", "permissions"}


class DjangoAuthProvider(AuthProvider):
    def __init__(self, endpoint: str, token: str, browser_origin: str):
        self.endpoint = endpoint
        self.token = token
        self.browser_origin = browser_origin

    def authenticate(self, request: Request) -> AuthenticatedUser | None:
        session = request.cookies.get(SESSION_COOKIE)
        if not session or not SESSION_PATTERN.fullmatch(session):
            return None
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            origins = request.headers.getlist("origin")
            if origins != [self.browser_origin]:
                raise AuthenticationOriginError()
        try:
            # Do not forward any user-supplied identity/authorization headers.
            # Never follow redirects, use proxy environment settings or retry.
            with httpx.Client(timeout=5.0, follow_redirects=False, trust_env=False) as client:
                result = client.get(
                    self.endpoint,
                    headers={
                        "Accept": "application/json",
                        "Authorization": "Bearer " + self.token,
                        "Cookie": SESSION_COOKIE + "=" + session,
                    },
                )
            data = result.json()
            if (result.status_code == 401 and isinstance(data, dict)
                    and data.get("error_code") == "authentication_required"):
                return None
            if result.status_code != 200 or not isinstance(data, dict):
                raise AuthenticationUnavailableError()
            if (set(data) != IDENTITY_FIELDS or type(data["is_active"]) is not bool
                    or not all(isinstance(data[key], str)
                               for key in ("external_user_id", "username", "role"))
                    or not isinstance(data["permissions"], list)
                    or not all(isinstance(key, str) for key in data["permissions"])):
                raise AuthenticationUnavailableError()
            return AuthenticatedUser.model_validate(data)
        except (httpx.HTTPError, ValueError, ValidationError) as exc:
            raise AuthenticationUnavailableError() from exc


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
            # Use a short independent read session; rental writes must start
            # BEGIN IMMEDIATE before any queries on their own session.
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
                return AuthenticatedUser(local_user_id=account.id, username=account.username,
                                         role=role, is_active=account.is_active,
                                         permissions=permissions)
        except (SQLAlchemyError, ValidationError) as exc:
            raise AuthenticationUnavailableError() from exc


def get_auth_provider(db: Session = Depends(get_db)) -> AuthProvider:
    # Never fall back to Django in local or unknown modes.
    if local.local_mode():
        try:
            return LocalAuthProvider(db, local.configured_origin())
        except local.LocalAuthUnavailable:
            return UnavailableAuthProvider()
    if os.getenv("RENTAL_AUTH_MODE", "django") != "django":
        return UnavailableAuthProvider()
    endpoint = os.environ.get("RENTAL_ACCOUNT_AUTH_URL", "")
    token = os.environ.get("RENTAL_ACCOUNT_SERVICE_TOKEN", "")
    browser_origin = os.environ.get("RENTAL_BROWSER_ORIGIN", "")
    try:
        url = urlsplit(endpoint)
        origin = urlsplit(browser_origin)
        # Only an explicitly configured endpoint and canonical browser origin.
        if (url.scheme not in ("http", "https") or not url.hostname
                or url.username or url.password or url.query or url.fragment
                or url.path != "/internal/auth/session/"
                or origin.scheme not in ("http", "https") or not origin.hostname
                or origin.username or origin.password or origin.query or origin.fragment
                or origin.path or browser_origin != f"{origin.scheme}://{origin.netloc}"
                or not TOKEN_PATTERN.fullmatch(token)):
            return UnavailableAuthProvider()
        # Reject malformed or overflowing ports before constructing a client.
        _ = url.port, origin.port
    except ValueError:
        return UnavailableAuthProvider()
    return DjangoAuthProvider(endpoint, token, browser_origin)
