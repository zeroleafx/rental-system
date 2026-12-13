
import pytest

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app.auth.dependencies import (
    get_current_user,
    require_permission,
    require_roles,
)
from app.auth.provider import AuthProvider, get_auth_provider
from app.auth.schemas import AuthenticatedUser, UserRole


class MockAuthProvider(AuthProvider):

    def __init__(self, user):
        self.user = user

    def authenticate(self, request):
        return self.user


def make_user(
    role=UserRole.CUSTOMER,
    is_active=True,
    permissions=None,
):
    return AuthenticatedUser(
        external_user_id="test-user-001",
        username="test_user",
        role=role,
        is_active=is_active,
        permissions=frozenset(permissions or []),
    )


@pytest.fixture
def test_app():
    app = FastAPI()

    @app.get("/api/v1/test-auth")
    def current_user(
        user=Depends(get_current_user),
    ):
        return user

    @app.get("/api/v1/test-customer")
    def customer_only(
        user=Depends(require_roles(UserRole.CUSTOMER)),
    ):
        return {"username": user.username}

    @app.post("/api/v1/test-checkout")
    def checkout(
        user=Depends(require_permission("checkout_rentals")),
    ):
        return {"username": user.username}

    yield app

    app.dependency_overrides.clear()


def set_mock_user(app, user):
    app.dependency_overrides[get_auth_provider] = (
        lambda: MockAuthProvider(user)
    )


@pytest.mark.security
def test_authentication_unavailable(test_app):

    with TestClient(test_app) as client:
        response = client.get("/api/v1/test-auth")

    assert response.status_code == 503


@pytest.mark.security
def test_unauthenticated_user(test_app):

    set_mock_user(test_app, None)

    with TestClient(test_app) as client:
        response = client.get("/api/v1/test-auth")

    assert response.status_code == 401


@pytest.mark.security
def test_inactive_user(test_app):

    user = make_user(is_active=False)
    set_mock_user(test_app, user)

    with TestClient(test_app) as client:
        response = client.get("/api/v1/test-auth")

    assert response.status_code == 403


@pytest.mark.security
def test_authenticated_customer(test_app):

    user = make_user()
    set_mock_user(test_app, user)

    with TestClient(test_app) as client:
        response = client.get("/api/v1/test-auth")

    assert response.status_code == 200
    assert response.json()["role"] == "Customer"


@pytest.mark.security
def test_customer_role_allowed(test_app):

    user = make_user(role=UserRole.CUSTOMER)
    set_mock_user(test_app, user)

    with TestClient(test_app) as client:
        response = client.get("/api/v1/test-customer")

    assert response.status_code == 200


@pytest.mark.security
def test_wrong_role_denied(test_app):

    user = make_user(role=UserRole.ADMIN)
    set_mock_user(test_app, user)

    with TestClient(test_app) as client:
        response = client.get("/api/v1/test-customer")

    assert response.status_code == 403


@pytest.mark.security
def test_customer_cannot_checkout(test_app):

    user = make_user(role=UserRole.CUSTOMER)
    set_mock_user(test_app, user)

    with TestClient(test_app) as client:
        response = client.post("/api/v1/test-checkout")

    assert response.status_code == 403


@pytest.mark.security
def test_admin_without_permission(test_app):

    user = make_user(role=UserRole.ADMIN)
    set_mock_user(test_app, user)

    with TestClient(test_app) as client:
        response = client.post("/api/v1/test-checkout")

    assert response.status_code == 403


@pytest.mark.security
def test_admin_with_permission(test_app):

    user = make_user(
        role=UserRole.ADMIN,
        permissions=["checkout_rentals"],
    )
    set_mock_user(test_app, user)

    with TestClient(test_app) as client:
        response = client.post("/api/v1/test-checkout")

    assert response.status_code == 200


@pytest.mark.security
def test_owner_has_permission(test_app):

    user = make_user(role=UserRole.OWNER)
    set_mock_user(test_app, user)

    with TestClient(test_app) as client:
        response = client.post("/api/v1/test-checkout")

    assert response.status_code == 200


@pytest.mark.security
def test_client_cannot_fake_identity(test_app):

    with TestClient(test_app) as client:
        response = client.get(
            "/api/v1/test-auth",
            headers={
                "X-User-Id": "fake-owner",
                "X-Role": "Owner",
            },
        )

    assert response.status_code == 503
