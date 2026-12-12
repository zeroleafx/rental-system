import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.auth.provider import AuthenticationUnavailableError, AuthProvider, get_auth_provider
from app.auth.schemas import AuthenticatedUser, UserRole
from app.routers.auth_session import router


class StubProvider(AuthProvider):
    def __init__(self, identity):
        self.identity = identity

    def authenticate(self, request):
        if isinstance(self.identity, Exception):
            raise self.identity
        return self.identity


def make_app(identity):
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_auth_provider] = lambda: StubProvider(identity)
    return app


def identity(role=UserRole.ADMIN, active=True):
    return AuthenticatedUser(
        external_user_id="private-id", username="demo", role=role,
        is_active=active, permissions=frozenset({"view_rentals", "checkout_rentals"}),
    )


@pytest.mark.contract
@pytest.mark.parametrize("role", list(UserRole))
def test_session_summary_output(role):
    with TestClient(make_app(identity(role))) as client:
        result = client.get("/api/v1/auth/me")
    assert result.status_code == 200
    assert result.headers["cache-control"] == "no-store"
    assert result.json() == {
        "username": "demo", "role": role.value,
        "permissions": ["checkout_rentals", "view_rentals"],
    }


@pytest.mark.security
@pytest.mark.parametrize("user,status,code", [
    (None, 401, "authentication_required"),
    (identity(active=False), 403, "account_inactive"),
    (AuthenticationUnavailableError(), 503, "authentication_unavailable"),
])
def test_session_rejects_and_does_not_cache(user, status, code):
    with TestClient(make_app(user)) as client:
        result = client.get("/api/v1/auth/me", headers={"X-User-Role": "Owner"})
    assert result.status_code == status
    assert result.json()["error_code"] == code
    assert result.headers["cache-control"] == "no-store"
