
from abc import ABC, abstractmethod

from fastapi import Request

from app.auth.schemas import AuthenticatedUser


class AuthenticationUnavailableError(Exception):
    """身分驗證服務尚未啟用或暫時無法使用。"""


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


def get_auth_provider() -> AuthProvider:
    return UnavailableAuthProvider()
