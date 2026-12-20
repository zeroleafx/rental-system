"""Browser account API backed by SQLite sessions."""
import hashlib
import secrets
import string
import time

from fastapi import APIRouter, Depends, HTTPException, Path, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.auth import local, reset_mailbox
from app.auth.attempts import attempt_limits
from app.auth.dependencies import auth_error, get_current_user
from app.auth.schemas import AuthenticatedUser, UserRole
from app.database import get_db
from app.models import AdminPermission, AuthSession, PasswordResetToken, Role, User
from app.services.transaction_service import begin_write_transaction
from app.services.user_service import find_authenticated_user


class SessionRead(BaseModel):
    username: str
    email: str | None = None
    role: UserRole
    permissions: list[str]


class Credentials(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=128)


class Registration(Credentials):
    username: str = Field(min_length=1, max_length=100)


class PasswordChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=1, max_length=128)


class PasswordResetRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)


class PasswordReset(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    code: str = Field(min_length=6, max_length=6, pattern=r"^[A-Z0-9]{6}$")
    new_password: str = Field(min_length=8, max_length=16)


class AccountRead(BaseModel):
    user_id: int
    username: str
    email: str | None = None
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
                    "error_code": "validation_error", "message": "Email、使用者名稱或密碼格式不正確", "details": None,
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
    return AccountRead(user_id=user.id, username=user.username, email=user.email, role=role.value.lower())


class UsernameCheck(BaseModel):
    username: str = Field(min_length=1, max_length=100)


def validated_username(value: str) -> str:
    username = value.strip()
    if not 3 <= len(username) <= 100:
        raise auth_error(422, "validation_error", "使用者名稱須為 3～100 個字元")
    return username


class EmailCheck(BaseModel):
    email: str = Field(min_length=3, max_length=254)


def validated_email(value: str) -> str:
    email = value.strip().casefold()
    if "@" not in email or len(email) > 254:
        raise auth_error(422, "validation_error", "請輸入有效的 Email")
    return email


def email_taken(db: Session, email: str) -> bool:
    return db.scalar(select(User.id).where(func.lower(User.email) == email)) is not None


@router.post("/check-email", dependencies=[Depends(require_local_write)])
def check_email(request: Request, data: EmailCheck, db: Session = Depends(get_db)):
    attempt_limits(request).check("check_email", request.client.host if request.client else "local", 30)
    # Display names may repeat, so only the email has to be unique.
    return {"available": not email_taken(db, validated_email(data.email))}


@router.post("/register", response_model=AccountRead, status_code=201,
             dependencies=[Depends(require_local_write)])
def register(request: Request, data: Registration, db: Session = Depends(get_db)):
    attempt_limits(request).check("register", request.client.host if request.client else "local", 8)
    username = validated_username(data.username)
    email = validated_email(data.email)
    if not 8 <= len(data.password) <= 16:
        raise auth_error(422, "invalid_password_length", "密碼須為 8～16 個字元")
    encoded = local.hash_password(data.password)
    db.execute(insert(Role).values(name="customer").on_conflict_do_nothing(index_elements=["name"]))
    role_id = db.scalar(select(Role.id).where(Role.name == "customer"))
    if email_taken(db, email):
        db.rollback()
        raise auth_error(409, "email_conflict", "此 Email 已註冊")
    user = User(username=username, email=email, password_hash=encoded, role_id=role_id)
    db.add(user)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        if "uq_users_email_ci" in str(exc.orig):
            raise auth_error(409, "email_conflict", "此 Email 已註冊") from exc
        raise
    user_id = user.id
    db.commit()
    request.state.actor_id = user_id
    return AccountRead(user_id=user_id, username=username, email=email, role="customer")


@router.post("/login", response_model=AccountRead)
def login(data: Credentials, request: Request, response: Response,
          origin: str = Depends(require_local_write), db: Session = Depends(get_db)):
    attempt_limits(request).check("login", data.email, 10)
    row = db.execute(select(User, Role.name).join(Role, Role.id == User.role_id)
                     .where(func.lower(User.email) == data.email.strip().casefold())).one_or_none()
    user, role_name = row if row else (None, None)
    eligible = user is not None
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
    if (user.email != data.email.strip().casefold() or user.password_hash != verified_hash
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
    request.state.actor_id = user.id
    account = account_read(user, role)
    db.commit()
    local.set_session_cookie(response, token, local.SESSION_SECONDS, origin)
    return account


@router.post("/activity", status_code=204, dependencies=[Depends(require_local_write)])
def record_activity(request: Request, identity: AuthenticatedUser = Depends(get_current_user),
                    db: Session = Depends(get_db)):
    now = int(time.time())
    token = local.request_token(request)
    if not token:
        raise auth_error(401, "authentication_required", "請重新登入")
    result = db.execute(update(AuthSession).where(
        AuthSession.token_hash == local.token_digest(token),
        AuthSession.user_id == identity.user_id,
        AuthSession.expires_at > now,
        AuthSession.last_active_at > now - local.IDLE_SECONDS,
    ).values(last_active_at=func.max(now, AuthSession.last_active_at)))
    if not result.rowcount:
        raise auth_error(401, "authentication_required", "請重新登入")
    db.commit()
    return Response(status_code=204)


@router.get("/me", response_model=SessionRead)
def session_summary(user: AuthenticatedUser = Depends(get_current_user)):
    return SessionRead(username=user.username, email=user.email, role=user.role, permissions=sorted(user.permissions))


@router.put("/username", response_model=AccountRead, dependencies=[Depends(require_local_write)])
def change_username(data: UsernameCheck, request: Request,
                    identity: AuthenticatedUser = Depends(get_current_user),
                    db: Session = Depends(get_db)):
    if identity.user_id is None:
        raise auth_error(403, "permission_denied", "僅限本機帳號修改使用者名稱")
    username = validated_username(data.username)
    begin_write_transaction(db)
    try:
        account = local.session_account(db, request)
        if account is None or not account[0].is_active or account[0].id != identity.user_id:
            raise auth_error(401, "authentication_required", "請重新登入")
        user, role_name = account
        if user.username != identity.username or local.ROLE_NAMES.get(role_name) != identity.role:
            raise auth_error(409, "account_target_changed", "帳號已變更，請重新查詢")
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
    if identity.user_id is None:
        raise auth_error(403, "permission_denied", "僅限本機帳號修改密碼")
    if not 8 <= len(data.new_password) <= 16:
        raise auth_error(422, "invalid_password_length", "密碼須為 8～16 個字元")
    account = local.session_account(db, request)
    user = account[0] if account else None
    if user is None or not user.is_active or user.id != identity.user_id:
        raise auth_error(401, "authentication_required", "請重新登入")
    verified_hash = user.password_hash
    if not local.verify_password(data.current_password, verified_hash):
        raise auth_error(400, "incorrect_current_password", "目前密碼不正確")
    encoded = local.hash_password(data.new_password)
    db.rollback()
    begin_write_transaction(db)
    account = local.session_account(db, request)
    user = account[0] if account else None
    if (user is None or user.id != identity.user_id or not user.is_active
            or user.password_hash != verified_hash):
        raise auth_error(401, "authentication_required", "請重新登入")
    user.password_hash = encoded
    db.execute(delete(PasswordResetToken).where(PasswordResetToken.user_id == user.id))
    db.execute(delete(AuthSession).where(
        AuthSession.user_id == user.id,
        AuthSession.token_hash != local.token_digest(local.request_token(request)),
    ))
    db.commit()
    return Response(status_code=204)


@router.post("/password-reset/request", dependencies=[Depends(require_local_write)])
def request_password_reset(data: PasswordResetRequest, request: Request, db: Session = Depends(get_db)):
    attempt_limits(request).check("request", data.email, 3)
    email = data.email.strip().casefold()
    begin_write_transaction(db)
    user = db.scalar(select(User).where(func.lower(User.email) == email, User.is_active.is_(True),
                                        User.password_hash.is_not(None)))
    if user is not None:
        now = int(time.time())
        db.execute(delete(PasswordResetToken).where(PasswordResetToken.user_id == user.id,
                                                    PasswordResetToken.used_at.is_(None)))
        code = "".join(secrets.choice(string.ascii_uppercase + string.digits) for _ in range(6))
        token_hash = hashlib.sha256(f"{email}\0{code}".encode("utf-8")).hexdigest()
        db.add(PasswordResetToken(token_hash=token_hash,
                                  user_id=user.id, expires_at=now + 15 * 60))
        try:
            reset_mailbox.deliver(request.app.state.reset_directory, token_hash, code)
        except OSError as exc:
            raise local.LocalAuthUnavailable() from exc
        db.commit()
    return {"message": "若帳號有效，請聯絡本機管理員取得驗證碼，15 分鐘內有效。"}


@router.post("/password-reset/confirm", dependencies=[Depends(require_local_write)])
def confirm_password_reset(data: PasswordReset, request: Request, db: Session = Depends(get_db)):
    attempt_limits(request).check("confirm", data.email, 5)
    now = int(time.time())
    email = data.email.strip().casefold()
    token_hash = hashlib.sha256(f"{email}\0{data.code}".encode("utf-8")).hexdigest()
    begin_write_transaction(db)
    token = db.get(PasswordResetToken, token_hash)
    if token is None or token.used_at is not None or now >= token.expires_at:
        raise auth_error(400, "invalid_reset_code", "驗證碼無效或已過期，請重新申請。")
    user = db.get(User, token.user_id)
    if user is None or not user.is_active or user.password_hash is None:
        raise auth_error(400, "invalid_reset_code", "驗證碼無效或已過期，請重新申請。")
    if local.verify_password(data.new_password, user.password_hash):
        raise auth_error(422, "password_reuse", "新密碼不得與舊密碼重複")
    user.password_hash = local.hash_password(data.new_password)
    token.used_at = now
    db.execute(delete(AuthSession).where(AuthSession.user_id == user.id))
    db.commit()
    return {"message": "密碼重設成功，請使用新密碼登入。"}


class PermissionUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    permissions: list[str] = Field(max_length=len(local.PERMISSION_KEYS))


class PermissionRead(BaseModel):
    user_id: int
    permissions: list[str]


def require_local_owner(request: Request, user: AuthenticatedUser = Depends(get_current_user)):
    local.configured_origin()
    if user.user_id is None or user.role != UserRole.OWNER:
        raise auth_error(403, "permission_denied", "僅限本機 Owner 管理權限")
    return user


def require_admin_target(db: Session, user_id: int):
    row = db.execute(select(User, Role.name).join(Role, Role.id == User.role_id)
                     .where(User.id == user_id, User.password_hash.is_not(None))).one_or_none()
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
                       .where(Role.name.in_(names), User.password_hash.is_not(None)).order_by(User.id))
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
        request.state.actor_id = db.scalar(
            delete(AuthSession).where(AuthSession.token_hash == local.token_digest(token)).returning(AuthSession.user_id)
        )
        db.commit()
    response = Response(status_code=204)
    local.set_session_cookie(response, "", 0, origin)
    return response
