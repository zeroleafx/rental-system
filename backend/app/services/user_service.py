from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.local import ROLE_NAMES
from app.auth.schemas import AuthenticatedUser
from app.models import Role, User


class UserIdentityError(Exception):
    """The authenticated local account no longer matches the stored account."""


def get_or_create_role(db: Session, role_name: str) -> Role:
    role = db.scalar(select(Role).where(Role.name == role_name))
    if role is None:
        role = Role(name=role_name)
        db.add(role)
        db.flush()
    return role


def find_authenticated_user(db: Session, identity: AuthenticatedUser) -> User | None:
    row = db.execute(
        select(User, Role.name)
        .join(Role, Role.id == User.role_id)
        .where(User.id == identity.user_id, User.password_hash.is_not(None),
               User.is_active.is_(True))
    ).one_or_none()
    if row is None:
        return None
    user, role_name = row
    if ROLE_NAMES.get(role_name) != identity.role or user.username != identity.username:
        return None
    return user


def sync_authenticated_user(db: Session, identity: AuthenticatedUser) -> User:
    if not identity.is_active:
        raise UserIdentityError("The account is inactive")
    user = find_authenticated_user(db, identity)
    if user is None:
        raise UserIdentityError("The authenticated account could not be verified")
    return user
