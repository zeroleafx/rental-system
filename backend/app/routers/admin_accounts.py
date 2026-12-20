from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from sqlalchemy import delete, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth import local
from app.auth.dependencies import auth_error, require_permission, require_roles
from app.auth.schemas import AuthenticatedUser, UserRole
from app.database import get_db
from app.models import AdminPermission, AuthSession, PasswordResetToken, Role, User
from app.routers.auth_session import SessionRoute, require_local_write
from app.services.transaction_service import begin_write_transaction

router = APIRouter(prefix="/api/v1/admin/accounts", tags=["admin-accounts"], route_class=SessionRoute)
AccountId = Annotated[int, Path(ge=1, le=2**53 - 1)]
Database = Annotated[Session, Depends(get_db)]


class ManagedAccount(BaseModel):
    user_id: int
    username: str
    email: str | None = None
    role: UserRole
    is_active: bool


class AccountPage(BaseModel):
    items: list[ManagedAccount]
    has_more: bool


class AccountStatusChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    is_active: StrictBool
    expected_active: StrictBool


class AccountDeletion(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_username: str = Field(min_length=1, max_length=100)


class RoleChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: UserRole
    expected_role: UserRole


def local_accounts():
    return select(User, Role.name).join(Role, Role.id == User.role_id).where(
        User.password_hash.is_not(None),
    )


def account_read(user: User, role_name: str) -> ManagedAccount:
    return ManagedAccount(user_id=user.id, username=user.username, email=user.email,
                          role=local.ROLE_NAMES[role_name], is_active=user.is_active)


def writable_account(db: Session, request: Request, user_id: int, permission: str | None = None) -> tuple[User, str]:
    begin_write_transaction(db)
    actor = local.session_account(db, request)
    if actor is None or not actor[0].is_active:
        raise auth_error(403, "permission_denied", "目前登入狀態無法管理帳號")
    actor_user, actor_role_name = actor
    actor_role = local.ROLE_NAMES.get(actor_role_name)
    if actor_role not in (UserRole.ADMIN, UserRole.OWNER):
        raise auth_error(403, "permission_denied", "沒有帳號管理權限")
    if actor_role == UserRole.ADMIN and permission is not None:
        grants = local.effective_grants(local.stored_grants(db, actor_user.id))
        if permission not in grants:
            raise auth_error(403, "permission_denied", "沒有帳號管理權限")

    row = db.execute(local_accounts().where(User.id == user_id)).one_or_none()
    if row is None or row[1] not in local.ROLE_NAMES:
        raise auth_error(404, "account_not_found", "找不到本機帳號")
    target, role_name = row
    role = local.ROLE_NAMES[role_name]
    if (role == UserRole.OWNER or target.id == actor_user.id
            or (actor_role == UserRole.ADMIN and role != UserRole.CUSTOMER)):
        raise auth_error(403, "permission_denied", "沒有操作此帳號的權限")
    return target, role_name


@router.get("", response_model=AccountPage)
def list_accounts(
    db: Database,
    identity: Annotated[AuthenticatedUser, Depends(require_roles(UserRole.ADMIN, UserRole.OWNER))],
    keyword: Annotated[str, Query(max_length=100)] = "",
    role: UserRole | None = None,
    is_active: bool | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0, le=2**53 - 1)] = 0,
):
    if identity.user_id is None:
        raise auth_error(403, "permission_denied", "僅限本機帳號管理")
    if identity.role == UserRole.ADMIN and "view_users" not in identity.permissions:
        raise auth_error(403, "permission_denied", "沒有帳號管理權限")
    permitted_roles = set(UserRole) if identity.role == UserRole.OWNER else {UserRole.CUSTOMER}
    if role is not None:
        permitted_roles.intersection_update({role})
    query = local_accounts().where(Role.name.in_([
        name for name, mapped_role in local.ROLE_NAMES.items() if mapped_role in permitted_roles
    ]))
    if keyword.strip():
        term = keyword.strip()
        query = query.where(or_(User.username.contains(term, autoescape=True),
                                User.email.contains(term, autoescape=True)))
    if is_active is not None:
        query = query.where(User.is_active == is_active)
    rows = db.execute(query.order_by(User.id).limit(limit + 1).offset(offset)).all()
    return AccountPage(items=[account_read(user, name) for user, name in rows[:limit]],
                       has_more=len(rows) > limit)


@router.patch("/{user_id}", response_model=ManagedAccount,
              dependencies=[Depends(require_local_write), Depends(require_permission("toggle_user_active"))])
def set_account_status(data: AccountStatusChange, user_id: AccountId, request: Request, db: Database):
    user, role_name = writable_account(db, request, user_id, "toggle_user_active")
    if user.is_active != data.expected_active:
        raise auth_error(409, "account_status_changed", "帳號狀態已變更，請重新查詢")
    user.is_active = data.is_active
    if not data.is_active:
        db.execute(delete(PasswordResetToken).where(PasswordResetToken.user_id == user.id))
        db.execute(delete(AuthSession).where(AuthSession.user_id == user.id))
    result = account_read(user, role_name)
    db.commit()
    return result


@router.delete("/{user_id}", status_code=204,
               dependencies=[Depends(require_local_write), Depends(require_permission("view_users"))])
def delete_account(data: AccountDeletion, user_id: AccountId, request: Request, db: Database):
    user, _ = writable_account(db, request, user_id)
    if user.username != data.expected_username:
        raise auth_error(409, "account_target_changed", "帳號已變更，請重新查詢")
    db.delete(user)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if getattr(exc.orig, "sqlite_errorname", None) == "SQLITE_CONSTRAINT_FOREIGNKEY":
            raise auth_error(409, "account_has_history", "帳號已有歷史紀錄，可停用但無法刪除") from exc
        raise
    return Response(status_code=204)


@router.patch("/{user_id}/role", response_model=ManagedAccount,
              dependencies=[Depends(require_local_write), Depends(require_roles(UserRole.OWNER))])
def change_account_role(data: RoleChange, user_id: AccountId, request: Request, db: Database):
    user, role_name = writable_account(db, request, user_id)
    current_role = local.ROLE_NAMES[role_name]
    if current_role != data.expected_role:
        raise auth_error(409, "account_target_changed", "帳號角色已變更，請重新查詢")
    if data.role not in (UserRole.CUSTOMER, UserRole.ADMIN):
        raise auth_error(422, "validation_error", "Owner 角色只能由初始設定指令建立")
    if current_role == data.role:
        return account_read(user, role_name)
    role = db.scalar(select(Role).where(Role.name == data.role.value.lower()))
    if role is None:
        role = Role(name=data.role.value.lower())
        db.add(role)
        db.flush()
    user.role_id = role.id
    db.execute(delete(PasswordResetToken).where(PasswordResetToken.user_id == user.id))
    # Any role transition starts with no inherited grants. Owner assigns Admin
    # permissions explicitly after promotion.
    db.execute(delete(AdminPermission).where(AdminPermission.user_id == user.id))
    db.execute(delete(AuthSession).where(AuthSession.user_id == user.id))
    db.commit()
    return account_read(user, role.name)


@router.post("/{user_id}/force-logout", status_code=204,
             dependencies=[Depends(require_local_write), Depends(require_permission("force_logout"))])
def force_logout(user_id: AccountId, request: Request, db: Database):
    user, _ = writable_account(db, request, user_id, "force_logout")
    actor = local.session_account(db, request)
    if actor is None or actor[0].id == user.id:
        raise auth_error(403, "permission_denied", "不能強制登出自己的帳號")
    db.execute(delete(AuthSession).where(AuthSession.user_id == user.id))
    db.commit()
    return Response(status_code=204)
