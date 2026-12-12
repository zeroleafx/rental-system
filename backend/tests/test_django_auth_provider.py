from unittest.mock import patch

import httpx
import pytest
from fastapi import Request

from app.auth.provider import (
    AuthenticationOriginError,
    AuthenticationUnavailableError,
    DjangoAuthProvider,
    UnavailableAuthProvider,
    get_auth_provider,
)

TOKEN = "a" * 48
SESSION = "s" * 32
ORIGIN = "http://localhost:5173"
ENDPOINT = "http://account:8000/internal/auth/session/"
IDENTITY = {
    "external_user_id": "account-1", "username": "sample",
    "role": "Admin", "is_active": True, "permissions": ["view_rentals"],
}


def request(method="GET", session=SESSION, origin=None):
    headers = [(b"authorization", b"untrusted"), (b"x-user-role", b"Owner")]
    if session is not None:
        headers.append((b"cookie", ("rental_account_session=" + session + "; other=private").encode()))
    if origin is not None:
        headers.append((b"origin", origin.encode()))
    return Request({"type": "http", "method": method, "headers": headers})


@pytest.fixture
def provider():
    return DjangoAuthProvider(ENDPOINT, TOKEN, ORIGIN)


@pytest.mark.security
def test_provider_is_opt_in(monkeypatch):
    for key in ("RENTAL_ACCOUNT_AUTH_URL", "RENTAL_ACCOUNT_SERVICE_TOKEN", "RENTAL_BROWSER_ORIGIN"):
        monkeypatch.delenv(key, raising=False)
    assert isinstance(get_auth_provider(), UnavailableAuthProvider)
    monkeypatch.setenv("RENTAL_ACCOUNT_AUTH_URL", ENDPOINT)
    monkeypatch.setenv("RENTAL_ACCOUNT_SERVICE_TOKEN", TOKEN)
    monkeypatch.setenv("RENTAL_BROWSER_ORIGIN", ORIGIN)
    assert isinstance(get_auth_provider(), DjangoAuthProvider)
    monkeypatch.setenv("RENTAL_ACCOUNT_AUTH_URL", ENDPOINT + "?bad=1")
    assert isinstance(get_auth_provider(), UnavailableAuthProvider)


@pytest.mark.security
def test_cookie_and_service_token_only(provider):
    with patch("app.auth.provider.httpx.Client") as client:
        getter = client.return_value.__enter__.return_value.get
        getter.return_value = httpx.Response(200, json=IDENTITY)
        identity = provider.authenticate(request())
    assert identity.role.value == "Admin"
    assert identity.permissions == {"view_rentals"}
    getter.assert_called_once_with(ENDPOINT, headers={
        "Accept": "application/json", "Authorization": "Bearer " + TOKEN,
        "Cookie": "rental_account_session=" + SESSION,
    })
    assert client.call_args.kwargs["follow_redirects"] is False
    assert client.call_args.kwargs["trust_env"] is False


@pytest.mark.security
@pytest.mark.parametrize("session", [None, "invalid"])
def test_no_valid_session(provider, session):
    with patch("app.auth.provider.httpx.Client") as client:
        assert provider.authenticate(request(session=session)) is None
        client.assert_not_called()


@pytest.mark.security
@pytest.mark.parametrize("origin", [None, "null", "http://evil.example", ORIGIN + "/"])
def test_write_requires_origin(provider, origin):
    with patch("app.auth.provider.httpx.Client") as client:
        with pytest.raises(AuthenticationOriginError):
            provider.authenticate(request(method="POST", origin=origin))
        client.assert_not_called()


@pytest.mark.security
def test_same_origin_write(provider):
    with patch("app.auth.provider.httpx.Client") as client:
        client.return_value.__enter__.return_value.get.return_value = httpx.Response(200, json=IDENTITY)
        assert provider.authenticate(request(method="PATCH", origin=ORIGIN)).is_active


@pytest.mark.security
@pytest.mark.parametrize("status,body", [
    (302, {}), (403, {"error_code": "service_forbidden"}), (503, {}),
    (401, {"error_code": "unexpected"}), (200, {}),
    (200, {**IDENTITY, "role": "owner"}),
    (200, {**IDENTITY, "is_active": "false"}),
    (200, {**IDENTITY, "permissions": "view_rentals"}),
    (200, {**IDENTITY, "extra": "bad"}),
])
def test_bad_service_response_fails_closed(provider, status, body):
    with patch("app.auth.provider.httpx.Client") as client:
        client.return_value.__enter__.return_value.get.return_value = httpx.Response(status, json=body)
        with pytest.raises(AuthenticationUnavailableError):
            provider.authenticate(request())


@pytest.mark.security
def test_timeout_fails_closed(provider):
    with patch("app.auth.provider.httpx.Client") as client:
        client.return_value.__enter__.return_value.get.side_effect = httpx.ReadTimeout("timeout")
        with pytest.raises(AuthenticationUnavailableError):
            provider.authenticate(request())


@pytest.mark.security
def test_expired_and_inactive(provider):
    with patch("app.auth.provider.httpx.Client") as client:
        getter = client.return_value.__enter__.return_value.get
        getter.return_value = httpx.Response(401, json={"error_code": "authentication_required"})
        assert provider.authenticate(request()) is None
        getter.return_value = httpx.Response(200, json={**IDENTITY, "is_active": False})
        assert not provider.authenticate(request()).is_active
