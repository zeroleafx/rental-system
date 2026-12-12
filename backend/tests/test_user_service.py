
import pytest

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth.schemas import AuthenticatedUser, UserRole
from app.database import Base, make_engine
from app.models import Role, User
from app.services.user_service import (
    UserIdentityError,
    get_user_by_external_id,
    sync_authenticated_user,
)


@pytest.fixture
def db(tmp_path):

    path = tmp_path / "user_identity.db"
    engine = make_engine(f"sqlite:///{path}")

    Base.metadata.create_all(engine)

    with Session(engine) as session:
        yield session

    engine.dispose()


def make_identity(
    external_user_id="external-001",
    username="customer01",
    role=UserRole.CUSTOMER,
    is_active=True,
):

    return AuthenticatedUser(
        external_user_id=external_user_id,
        username=username,
        role=role,
        is_active=is_active,
    )


def test_create_external_user(db):

    identity = make_identity()

    user = sync_authenticated_user(db, identity)

    db.commit()

    assert user.id is not None
    assert user.external_user_id == "external-001"
    assert user.username == "customer01"
    assert user.password_hash is None
    assert user.is_active is True


def test_same_external_id_reuses_user(db):

    identity = make_identity()

    first_user = sync_authenticated_user(db, identity)
    first_id = first_user.id

    db.commit()

    second_user = sync_authenticated_user(db, identity)

    db.commit()

    count = db.scalar(
        select(func.count()).select_from(User)
    )

    assert first_id == second_user.id
    assert count == 1


def test_username_update_keeps_user_id(db):

    user = sync_authenticated_user(
        db,
        make_identity(),
    )

    original_id = user.id

    db.commit()

    updated_user = sync_authenticated_user(
        db,
        make_identity(username="new_customer"),
    )

    db.commit()

    assert updated_user.id == original_id
    assert updated_user.username == "new_customer"


def test_role_update(db):

    user = sync_authenticated_user(
        db,
        make_identity(),
    )

    original_id = user.id

    db.commit()

    updated_user = sync_authenticated_user(
        db,
        make_identity(role=UserRole.ADMIN),
    )

    db.commit()

    role = db.get(Role, updated_user.role_id)

    assert updated_user.id == original_id
    assert role.name == "Admin"


@pytest.mark.security
def test_inactive_identity_rejected(db):

    identity = make_identity(is_active=False)

    with pytest.raises(UserIdentityError):
        sync_authenticated_user(db, identity)

    count = db.scalar(
        select(func.count()).select_from(User)
    )

    assert count == 0


@pytest.mark.security
def test_duplicate_username_rejected(db):

    sync_authenticated_user(
        db,
        make_identity(),
    )

    db.commit()

    another_identity = make_identity(
        external_user_id="external-002",
    )

    with pytest.raises(UserIdentityError):
        sync_authenticated_user(db, another_identity)

    assert get_user_by_external_id(
        db,
        "external-002",
    ) is None


@pytest.mark.security
def test_existing_local_user_not_auto_linked(db):

    role = Role(name="Customer")

    db.add(role)
    db.flush()

    local_user = User(
        username="customer01",
        password_hash="test-placeholder",
        role_id=role.id,
        is_active=True,
    )

    db.add(local_user)
    db.commit()

    with pytest.raises(UserIdentityError):
        sync_authenticated_user(
            db,
            make_identity(),
        )

    assert local_user.external_user_id is None


def test_user_lookup(db):

    user = sync_authenticated_user(
        db,
        make_identity(),
    )

    db.commit()

    result = get_user_by_external_id(
        db,
        "external-001",
    )

    assert result.id == user.id

    assert get_user_by_external_id(
        db,
        "not-found",
    ) is None


def test_identity_transaction_rollback(db):

    sync_authenticated_user(
        db,
        make_identity(),
    )

    db.rollback()

    assert get_user_by_external_id(
        db,
        "external-001",
    ) is None
