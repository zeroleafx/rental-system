"""Single browser account API; local authentication is opt-in in Phase 12.3."""
import secrets
import time

from fastapi import APIRouter, Depends, HTTPException, Path, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.auth import local
from app.auth.dependencies import auth_error, get_current_user
from app.auth.provider import AuthProvider, DjangoAuthProvider, LocalAuthProvider, get_auth_provider
from app.auth.schemas import AuthenticatedUser, UserRole
from app.database import get_db
from app.models import AdminPermission, AuthSession, Role, User
from app.services.transaction_service import begin_write_transaction
from app.services.user_service import find_authenticated_user


class SessionRead(BaseModel):
    username: str
    role: UserRole
    permissions: list[str]


class Credentials(BaseModel):
    username: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=1, max_length=128)


class PasswordChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=1, max_length=128)


class AccountRead(BaseModel):
    user_id: int
    username: str
    role: str


class SessionRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def handle(request: Request):
            try:
                response = await handler(request)
            except HTTPException as exc:
                if not isinstance(exc.detail, dict) or "error_code" not in exc.detail:
                    raise
                response = JSONResponse(status_code=exc.status_code, content=exc.detail)
            except RequestValidationError:
                # Default FastAPI validation errors may include the submitted password.
                response = JSONResponse(status_code=422, content={
                    "error_code": "validation_error", "message": "帳號或密碼格式不正確", "details": None,
                })
            except (local.LocalAuthUnavailable, SQLAlchemyError):
                response = JSONResponse(status_code=503, content={
                    "error_code": "authentication_unavailable", "message": "身分驗證服務目前無法使用",
                    "details": None,
                })
            response.headers["Cache-Control"] = "no-store"
            return response

        return handle


router = APIRouter(prefix="/api/v1/auth", tags=["auth"], route_class=SessionRoute)


def require_local_write(request: Request) -> str:
    origin = local.configured_origin()
    supplied_origins = request.headers.getlist("origin")
    if (request.headers.getlist("x-auth-request") != ["1"]
            or (supplied_origins and not local.matches_browser_origin(origin, supplied_origins))):
        raise auth_error(403, "permission_denied", "無法驗證操作來源")
    # Non-browser clients can omit Origin but must send the custom header.
    return origin


def account_read(user: User, role: UserRole) -> AccountRead:
    # Keep upstream register/login response shape; /me uses the rental contract.
    return AccountRead(user_id=user.id, username=user.username, role=role.value.lower())


class UsernameCheck(BaseModel):
    username: str = Field(min_length=1, max_length=100)


def validated_username(value: str) -> str:
    username = value.strip()
    if not 3 <= len(username) <= 100:
        raise auth_error(422, "validation_error", "帳號須為 3～100 個字元")
    return username


@router.post("/check-username", dependencies=[Depends(require_local_write)])
def check_username(data: UsernameCheck, db: Session = Depends(get_db)):
    username = validated_username(data.username)
    return {"available": db.scalar(select(User.id).where(User.username == username)) is None}


@router.post("/register", response_model=AccountRead, status_code=201,
             dependencies=[Depends(require_local_write)])
def register(data: Credentials, db: Session = Depends(get_db)):
    username = validated_username(data.username)
    if not 8 <= len(data.password) <= 16:
        raise auth_error(422, "invalid_password_length", "密碼須為 8～16 個字元")
    encoded = local.hash_password(data.password)
    db.execute(insert(Role).values(name="customer").on_conflict_do_nothing(index_elements=["name"]))
    role_id = db.scalar(select(Role.id).where(Role.name == "customer"))
    user_id = db.scalar(
        insert(User).values(username=username, password_hash=encoded, role_id=role_id)
        .on_conflict_do_nothing(index_elements=["username"]).returning(User.id)
    )
    if user_id is None:
        db.rollback()
        raise auth_error(409, "username_conflict", "帳號已存在")
    db.commit()
    return AccountRead(user_id=user_id, username=username, role="customer")


@router.post("/login", response_model=AccountRead)
def login(data: Credentials, request: Request, response: Response,
          origin: str = Depends(require_local_write), db: Session = Depends(get_db)):
    row = db.execute(select(User, Role.name).join(Role, Role.id == User.role_id)
                     .where(User.username == data.username.strip())).one_or_none()
    user, role_name = row if row else (None, None)
    # External-linked accounts require a separately authorized migration; no
    # password-less login or username-based takeover of an external identity.
    eligible = user is not None and user.external_user_id is None
    valid = local.verify_password(data.password, user.password_hash if eligible else None)
    role = local.ROLE_NAMES.get(role_name)
    if not valid or not eligible or not user.is_active or role is None:
        raise auth_error(401, "invalid_credentials", "帳號或密碼錯誤")
    user_id, verified_hash = user.id, user.password_hash
    db.rollback()
    begin_write_transaction(db)
    row = db.execute(select(User, Role.name).join(Role, Role.id == User.role_id)
                     .where(User.id == user_id)).one_or_none()
    if row is None:
        raise auth_error(401, "invalid_credentials", "帳號或密碼錯誤")
    user, role_name = row
    role = local.ROLE_NAMES.get(role_name)
    if (user.username != data.username.strip() or user.password_hash != verified_hash or user.external_user_id is not None
            or not user.is_active or role is None):
        raise auth_error(401, "invalid_credentials", "帳號或密碼錯誤")
    now = int(time.time())
    db.execute(delete(AuthSession).where(AuthSession.expires_at <= now))
    old_token = local.request_token(request)
    if old_token:
        db.execute(delete(AuthSession).where(AuthSession.token_hash == local.token_digest(old_token)))
    token = secrets.token_urlsafe(32)
    db.add(AuthSession(token_hash=local.token_digest(token), user_id=user.id,
                       expires_at=now + local.SESSION_SECONDS))
    account = account_read(user, role)
    db.commit()
    local.set_session_cookie(response, token, local.SESSION_SECONDS, origin)
    return account


@router.get("/mode")
def auth_mode(provider: AuthProvider = Depends(get_auth_provider)):
    if isinstance(provider, LocalAuthProvider):
        return {"mode": "local"}
    if isinstance(provider, DjangoAuthProvider):
        return {"mode": "django"}
    raise auth_error(503, "authentication_unavailable", "身分驗證服務目前無法使用")


@router.get("/me", response_model=SessionRead)
def session_summary(user: AuthenticatedUser = Depends(get_current_user)):
    return SessionRead(username=user.username, role=user.role, permissions=sorted(user.permissions))


@router.put("/username", response_model=AccountRead, dependencies=[Depends(require_local_write)])
def change_username(data: UsernameCheck, request: Request,
                    identity: AuthenticatedUser = Depends(get_current_user),
                    db: Session = Depends(get_db)):
    if identity.local_user_id is None:
        raise auth_error(403, "permission_denied", "僅限本機帳號修改使用者名稱")
    username = validated_username(data.username)
    begin_write_transaction(db)
    try:
        account = local.session_account(db, request)
        if account is None or not account[0].is_active or account[0].id != identity.local_user_id:
            raise auth_error(401, "authentication_required", "請重新登入")
        user, role_name = account
        if user.username != identity.username or local.ROLE_NAMES.get(role_name) != identity.role:
            raise auth_error(409, "account_target_changed", "帳號已變更，請重新查詢")
        if db.scalar(select(User.id).where(User.username == username, User.id != user.id)) is not None:
            raise auth_error(409, "username_conflict", "帳號已存在")
        user.username = username
        result = account_read(user, identity.role)
        db.commit()
        return result
    except Exception:
        # Release the SQLite write lock immediately on every failure path.
        db.rollback()
        raise


@router.put("/password", status_code=204, dependencies=[Depends(require_local_write)])
def change_password(data: PasswordChange, request: Request,
                    identity: AuthenticatedUser = Depends(get_current_user),
                    db: Session = Depends(get_db)):
    if identity.local_user_id is None:
        raise auth_error(403, "permission_denied", "僅限本機帳號修改密碼")
    if not 8 <= len(data.new_password) <= 16:
        raise auth_error(422, "invalid_password_length", "密碼須為 8～16 個字元")
    account = local.session_account(db, request)
    user = account[0] if account else None
    if user is None or not user.is_active or user.id != identity.local_user_id:
        raise auth_error(401, "authentication_required", "請重新登入")
    verified_hash = user.password_hash
    if not local.verify_password(data.current_password, verified_hash):
        raise auth_error(400, "incorrect_current_password", "目前密碼不正確")
    encoded = local.hash_password(data.new_password)
    db.rollback()
    begin_write_transaction(db)
    account = local.session_account(db, request)
    user = account[0] if account else None
    if (user is None or user.id != identity.local_user_id or not user.is_active
            or user.password_hash != verified_hash):
        raise auth_error(401, "authentication_required", "請重新登入")
    user.password_hash = encoded
    db.execute(delete(AuthSession).where(
        AuthSession.user_id == user.id,
        AuthSession.token_hash != local.token_digest(local.request_token(request)),
    ))
    db.commit()
    return Response(status_code=204)


class PermissionUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    permissions: list[str] = Field(max_length=len(local.PERMISSION_KEYS))


class PermissionRead(BaseModel):
    user_id: int
    permissions: list[str]


def require_local_owner(request: Request, user: AuthenticatedUser = Depends(get_current_user)):
    local.configured_origin()
    if user.local_user_id is None or user.role != UserRole.OWNER:
        raise auth_error(403, "permission_denied", "僅限本機 Owner 管理權限")
    return user


def require_admin_target(db: Session, user_id: int):
    row = db.execute(select(User, Role.name).join(Role, Role.id == User.role_id)
                     .where(User.id == user_id, User.external_user_id.is_(None),
                            User.password_hash.is_not(None))).one_or_none()
    if row is None or local.ROLE_NAMES.get(row[1]) != UserRole.ADMIN:
        raise auth_error(404, "admin_not_found", "找不到指定的本機管理員")


class AdminAccountRead(BaseModel):
    user_id: int
    username: str
    is_active: bool


@router.get("/admin-permissions", response_model=list[AdminAccountRead],
            dependencies=[Depends(require_local_owner)])
def list_admin_accounts(db: Session = Depends(get_db)):
    names = [name for name, role in local.ROLE_NAMES.items() if role == UserRole.ADMIN]
    users = db.scalars(select(User).join(Role, Role.id == User.role_id)
                       .where(Role.name.in_(names), User.external_user_id.is_(None),
                              User.password_hash.is_not(None)).order_by(User.id))
    return [AdminAccountRead(user_id=user.id, username=user.username, is_active=user.is_active)
            for user in users]


@router.get("/admin-permissions/{user_id}", response_model=PermissionRead,
            dependencies=[Depends(require_local_owner)])
def read_admin_permissions(user_id: int = Path(ge=1, le=2**63 - 1),
                           db: Session = Depends(get_db)):
    require_admin_target(db, user_id)
    return PermissionRead(user_id=user_id, permissions=sorted(local.effective_grants(
        local.stored_grants(db, user_id))))


@router.put("/admin-permissions/{user_id}", response_model=PermissionRead)
def update_admin_permissions(data: PermissionUpdate, user_id: int = Path(ge=1, le=2**63 - 1),
                             owner: AuthenticatedUser = Depends(require_local_owner),
                             db: Session = Depends(get_db)):
    grants = frozenset(data.permissions)
    if len(grants) != len(data.permissions) or grants != local.effective_grants(grants):
        raise auth_error(422, "validation_error", "權限必須有效、不重複且包含主要權限")
    begin_write_transaction(db)
    if find_authenticated_user(db, owner) is None:
        raise auth_error(403, "permission_denied", "操作者身分已變更")
    require_admin_target(db, user_id)
    db.execute(delete(AdminPermission).where(AdminPermission.user_id == user_id))
    db.add_all(AdminPermission(user_id=user_id, permission_key=key) for key in grants)
    db.commit()
    return PermissionRead(user_id=user_id, permissions=sorted(grants))


@router.post("/logout", status_code=204)
def logout(request: Request, origin: str = Depends(require_local_write),
           db: Session = Depends(get_db)):
    token = local.request_token(request)
    if token:
        db.execute(delete(AuthSession).where(AuthSession.token_hash == local.token_digest(token)))
        db.commit()
    response = Response(status_code=204)
    local.set_session_cookie(response, "", 0, origin)
    return response
