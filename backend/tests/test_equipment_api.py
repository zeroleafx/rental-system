import os
import subprocess
import sys

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.database import get_db, make_engine
from app.main import app
from app.models import Equipment

EQUIPMENT_URL = "/api/v1/equipment"
PUBLIC_FIELDS = {
    "equipment_id",
    "name",
    "category",
    "daily_rate",
    "description",
    "is_listed",
    "has_photo",
}


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    path = tmp_path_factory.mktemp("equipment") / "test.db"
    url = f"sqlite:///{path}"
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        env={**os.environ, "DATABASE_URL": url},
        check=True,
    )
    engine = make_engine(url)
    with Session(engine) as session:
        session.add_all(
            Equipment(
                equipment_id=equipment_id,
                name=name,
                category="camera",
                daily_rate=1200,
                description="Test fixture",
                is_listed=is_listed,
            )
            for equipment_id, name, is_listed in [
                (1, "Listed camera", True),
                (2, "Unlisted camera", False),
            ]
        )
        session.commit()

    def test_session():
        with Session(engine) as session:
            yield session

    overrides = app.dependency_overrides.copy()
    app.dependency_overrides[get_db] = test_session
    try:
        # Compose separately verifies the real startup lifecycle.
        api_client = TestClient(app)
        try:
            yield api_client
        finally:
            api_client.close()
    finally:
        app.dependency_overrides = overrides
        engine.dispose()


@pytest.mark.contract
def test_equipment_list_matches_detail_contract(client):
    listing = client.get(EQUIPMENT_URL)
    detail = client.get(f"{EQUIPMENT_URL}/1")

    assert listing.status_code == detail.status_code == 200
    assert listing.json() == [detail.json()]
    assert set(detail.json()) == PUBLIC_FIELDS
    assert detail.json()["daily_rate"] == 1200


@pytest.mark.parametrize("equipment_id", ["0", "invalid", "1.0", str(2**63)])
def test_invalid_equipment_ids_return_validation_error(client, equipment_id):
    response = client.get(f"{EQUIPMENT_URL}/{equipment_id}")

    assert response.status_code == 422
    assert set(response.json()) == {"error_code", "message", "details"}
    assert response.json()["error_code"] == "validation_error"
# 用零、文字、小數字串與超出上限的器材編號測試查詢。
# 每一種無效輸入都應回傳 422 和相同的三個錯誤欄位。


@pytest.mark.security
def test_unlisted_equipment_is_not_public(client):
    missing = client.get(f"{EQUIPMENT_URL}/999")
    unlisted = client.get(f"{EQUIPMENT_URL}/2")

    assert missing.status_code == unlisted.status_code == 404
    assert unlisted.json()["error_code"] == missing.json()["error_code"] == "equipment_not_found"
    assert "Unlisted camera" not in unlisted.text
    assert all(item["equipment_id"] != 2 for item in client.get(EQUIPMENT_URL).json())
