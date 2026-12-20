
from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import User
from app.services.user_service import (
    UserIdentityError,
    sync_authenticated_user,
)

from app.auth.provider import (
    AuthenticationOriginError,
    AuthenticationRoleError,
    AuthenticationUnavailableError,
    AuthProvider,
    get_auth_provider,
)
from app.auth.schemas import AuthenticatedUser, UserRole


def auth_error(status_code, error_code, message):
    return HTTPException(
        status_code=status_code,
        detail={
            "error_code": error_code,
            "message": message,
            "details": None,
        },
    )


def get_current_user(
    request: Request,
    provider: AuthProvider = Depends(get_auth_provider),
) -> AuthenticatedUser:

    try:
        user = provider.authenticate(request)

    except AuthenticationOriginError as exc:
        raise auth_error(
            403,
            "permission_denied",
            "無法驗證操作來源",
        ) from exc

    except AuthenticationRoleError as exc:
        raise auth_error(403, "permission_denied", "您的角色無法執行此操作") from exc

    except AuthenticationUnavailableError as exc:
        raise auth_error(
            503,
            "authentication_unavailable",
            "身分驗證服務目前無法使用",
        ) from exc

    if user is None:
        raise auth_error(
            401,
            "authentication_required",
            "請先登入",
        )

    request.state.actor_id = user.user_id
    if not user.is_active:
        raise auth_error(
            403,
            "account_inactive",
            "此帳號已停用",
        )

    return user


def require_roles(*allowed_roles: UserRole):

    def check_role(
        user: AuthenticatedUser = Depends(get_current_user),
    ) -> AuthenticatedUser:

        if user.role not in allowed_roles:
            raise auth_error(
                403,
                "permission_denied",
                "您的角色無法執行此操作",
            )

        return user

    return check_role


def require_permission(permission: str):

    def check_permission(
        user: AuthenticatedUser = Depends(get_current_user),
    ) -> AuthenticatedUser:

        if user.role == UserRole.OWNER:
            return user

        if user.role != UserRole.ADMIN:
            raise auth_error(
                403,
                "permission_denied",
                "您沒有執行此操作的權限",
            )

        if permission not in user.permissions:
            raise auth_error(
                403,
                "permission_denied",
                "您沒有執行此操作的權限",
            )

        return user

    return check_permission

def get_current_local_user(
    identity: AuthenticatedUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> User:

    try:
        user = sync_authenticated_user(db, identity)

    except UserIdentityError as exc:
        db.rollback()

        raise auth_error(
            409,
            "user_identity_conflict",
            str(exc),
        ) from exc

    return user
