
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.schemas import AuthenticatedUser
from app.models import Role, User


class UserIdentityError(Exception):
    """使用者身分對應失敗。"""


def get_or_create_role(db: Session, role_name: str) -> Role:

    role = db.scalar(
        select(Role).where(Role.name == role_name)
    )

    if role is None:
        role = Role(name=role_name)

        db.add(role)
        db.flush()

    return role


def get_user_by_external_id(
    db: Session,
    external_user_id: str,
) -> User | None:

    return db.scalar(
        select(User).where(
            User.external_user_id == external_user_id
        )
    )


def sync_authenticated_user(
    db: Session,
    identity: AuthenticatedUser,
) -> User:

    if not identity.is_active:
        raise UserIdentityError("此帳號已停用")

    user = get_user_by_external_id(
        db,
        identity.external_user_id,
    )

    username_owner = db.scalar(
        select(User).where(
            User.username == identity.username
        )
    )

    if username_owner is not None:
        if user is None or username_owner.id != user.id:
            raise UserIdentityError(
                "使用者名稱已被其他帳號使用"
            )

    role = get_or_create_role(
        db,
        identity.role.value,
    )

    if user is None:

        user = User(
            external_user_id=identity.external_user_id,
            username=identity.username,
            password_hash=None,
            role_id=role.id,
            is_active=True,
        )

        db.add(user)

    else:

        user.username = identity.username
        user.role_id = role.id
        user.is_active = identity.is_active

    db.flush()

    return user
