
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.schemas import AuthenticatedUser
from app.auth.local import ROLE_NAMES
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

    if external_user_id is None:
        return None
    return db.scalar(
        select(User).where(
            User.external_user_id == external_user_id
        )
    )


def find_authenticated_user(db: Session, identity: AuthenticatedUser) -> User | None:
    if identity.local_user_id is None:
        return get_user_by_external_id(db, identity.external_user_id)
    row = db.execute(select(User, Role.name).join(Role, Role.id == User.role_id)
                     .where(User.id == identity.local_user_id,
                            User.external_user_id.is_(None),
                            User.password_hash.is_not(None), User.is_active.is_(True))).one_or_none()
    if row is None:
        return None
    user, role_name = row
    if ROLE_NAMES.get(role_name) != identity.role or user.username != identity.username:
        return None
    return user


def sync_authenticated_user(
    db: Session,
    identity: AuthenticatedUser,
) -> User:

    if not identity.is_active:
        raise UserIdentityError("此帳號已停用")

    if identity.local_user_id is not None:
        user = find_authenticated_user(db, identity)
        if user is None:
            raise UserIdentityError("本機帳號身分已變更")
        return user

    user = get_user_by_external_id(db, identity.external_user_id)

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
