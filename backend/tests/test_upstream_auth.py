import subprocess
import sys

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db, make_engine
from app.main import app
from app.models import AuthSession, User

AUTH = "/api/v1/auth"
HEADERS = {"X-Auth-Request": "1", "Origin": "http://localhost:5173"}
CREDENTIALS = {"username": "customer_a", "email": "customer_a@example.com", "password": "example-test-123"}


@pytest.mark.security
def test_registration_login_and_session_revocation(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'auth.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("AUTH_SECURE_COOKIE", "false")
    monkeypatch.setenv("RENTAL_BROWSER_ORIGIN", "http://localhost:5173")
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], check=True)
    engine = make_engine(url)

    def test_db():
        with Session(engine) as session:
            yield session

    monkeypatch.setitem(app.dependency_overrides, get_db, test_db)
    client = TestClient(app)
    try:
        assert client.get(f"{AUTH}/me").status_code == 401
        assert client.post(f"{AUTH}/register", json=CREDENTIALS).status_code == 403

        register = client.post(
            f"{AUTH}/register", json={**CREDENTIALS, "role": "admin"}, headers=HEADERS
        )
        assert register.status_code == 201
        assert register.json() == {"user_id": 1, "username": "customer_a", "email": "customer_a@example.com", "role": "customer"}
        assert client.post(f"{AUTH}/register", json=CREDENTIALS, headers=HEADERS).status_code == 409

        wrong_password = {**CREDENTIALS, "password": "wrong-password"}
        assert client.post(f"{AUTH}/login", json=wrong_password, headers=HEADERS).status_code == 401
        login = client.post(f"{AUTH}/login", json=CREDENTIALS, headers=HEADERS)
        assert login.status_code == 200
        assert "HttpOnly" in login.headers["set-cookie"]
        assert "SameSite=strict" in login.headers["set-cookie"]
        token = client.cookies["rental_session"]
        assert client.get(f"{AUTH}/me").json() == {"username": "customer_a", "email": "customer_a@example.com", "role": "Customer", "permissions": []}
        with Session(engine) as db:
            assert db.scalar(select(User.password_hash)).startswith("scrypt$")
            assert db.scalar(select(AuthSession.token_hash)) != token

        assert client.post(f"{AUTH}/logout").status_code == 403
        assert client.post(f"{AUTH}/logout", headers=HEADERS).status_code == 204
        client.cookies.set("rental_session", token)
        assert client.get(f"{AUTH}/me").status_code == 401
    finally:
        client.close()
        engine.dispose()
