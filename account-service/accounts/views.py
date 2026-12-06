
import token
import json
import hashlib
import os
import secrets
from pathlib import Path
from urllib.parse import quote

from django.conf import settings
from django.shortcuts import render, redirect
from django.views.decorators.http import require_http_methods
from django.core.mail import send_mail
from django.urls import reverse, resolve, Resolver404
from django.utils.http import url_has_allowed_host_and_scheme
from urllib.parse import urlsplit

from accounts.decorators import role_required, login_required
from accounts.services import create_user, authenticate_user
from accounts.services import (
    create_user,
    authenticate_user,
    get_user_by_id,
    get_all_users,
    set_user_active,
    set_user_role,
    increment_token_version,
    change_password,
    _find_user_by_email,
    create_password_reset_token,
    reset_password_with_token,
    verify_password_reset_token,
    ADMIN_PERMISSION_GROUPS,
    get_admin_permissions,
    set_admin_permissions,
    require_admin_permission,
)
from django.http import HttpResponseForbidden, HttpResponseBadRequest
import gspread
from google_sheets.client import (
    _saved_config, get_google_client, get_spreadsheet, get_worksheet,
)


def _clear_google_sheets_caches():
    get_google_client.cache_clear()
    get_spreadsheet.cache_clear()
    get_worksheet.cache_clear()


class SpreadsheetSetupError(ValueError):
    pass


def _validate_spreadsheet_editor_access(client, spreadsheet_id):
    """Check Drive's effective edit capability for this service account."""
    response = client.http_client.session.get(
        f"https://www.googleapis.com/drive/v3/files/{quote(spreadsheet_id, safe='')}",
        params={"fields": "id,name,mimeType,capabilities(canEdit)"},
        timeout=15,
    )
    if response.status_code == 404:
        raise SpreadsheetSetupError(
            "The spreadsheet was not found or is not shared with this service account."
        )
    if response.status_code in (401, 403):
        raise SpreadsheetSetupError(
            "The service account cannot inspect this spreadsheet's permissions. "
            "Share it with the service account as an Editor."
        )
    response.raise_for_status()
    file_info = response.json()

    if file_info.get("mimeType") != "application/vnd.google-apps.spreadsheet":
        raise SpreadsheetSetupError("The supplied ID is not a Google spreadsheet.")
    if not file_info.get("capabilities", {}).get("canEdit", False):
        raise SpreadsheetSetupError(
            "The service account has no edit access. Share the spreadsheet with its "
            "client_email and grant Editor access."
        )


def google_sheets_setup_view(request):
    """One-time, token-protected setup for this server's Google connection."""
    configured = False
    try:
        from google_sheets.client import _get_credentials_path, _get_spreadsheet_id
        _get_credentials_path()
        _get_spreadsheet_id()
        configured = True
    except (EnvironmentError, OSError, AttributeError):
        pass
    saved_config = _saved_config()
    environment_token = os.getenv("ORDERSYS_SETUP_TOKEN", "")
    if environment_token and hashlib.sha256(environment_token.encode()).hexdigest() != saved_config.get("setup_token_hash"):
        setup_token = environment_token
    else:
        setup_token = ""
    submitted_token = request.POST.get("setup_token", "")
    setup_token_reused = bool(
        submitted_token
        and saved_config.get("setup_token_hash")
        and hashlib.sha256(submitted_token.encode()).hexdigest()
        == saved_config.get("setup_token_hash")
    )
    error = None
    success = None

    if request.method == "POST":
        if configured:
            return redirect("home")
        if setup_token_reused or not setup_token:
            error = "Setup token \u5c1a\u672a\u91cd\u8a2d\u3002\u8acb\u5148\u5728\u4f3a\u670d\u5668\u8a2d\u5b9a\u65b0\u7684 ORDERSYS_SETUP_TOKEN\uff0c\u7136\u5f8c\u91cd\u65b0\u555f\u52d5\u7db2\u7ad9\u3002"
        elif not secrets.compare_digest(submitted_token, setup_token):
            error = "Setup token \u8f38\u5165\u932f\u8aa4\uff0c\u8acb\u78ba\u8a8d\u8207\u4f3a\u670d\u5668\u76ee\u524d\u8a2d\u5b9a\u7684 token \u5b8c\u5168\u76f8\u540c\u3002"
        else:
            upload = request.FILES.get("service_account")
            spreadsheet_id = request.POST.get("spreadsheet_id", "").strip()
            if not upload or not spreadsheet_id:
                error = "請選擇 service account JSON 並填入 Google Sheets ID。"
            elif upload.size > 1024 * 1024:
                error = "JSON 檔案不可大於 1 MB。"
            else:
                private_dir = Path(settings.BASE_DIR) / ".private"
                private_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
                credentials_path = private_dir / "service_account.json"
                try:
                    data = json.loads(upload.read().decode("utf-8"))
                    if not isinstance(data, dict) or data.get("type") != "service_account":
                        raise ValueError("這不是 Google service account JSON。")
                    credentials_path.write_text(json.dumps(data), encoding="utf-8")
                    try:
                        client = gspread.service_account(filename=str(credentials_path))
                        spreadsheet = client.open_by_key(spreadsheet_id)
                        _validate_spreadsheet_editor_access(client, spreadsheet_id)
                        from google_sheets.setup_sheets import (
                            initialize_required_sheets,
                            validate_required_sheets,
                        )
                        sheet_issues = validate_required_sheets(
                            spreadsheet, allow_missing=True
                        )
                        if sheet_issues:
                            raise SpreadsheetSetupError("; ".join(sheet_issues))
                        initialize_required_sheets(spreadsheet)
                        sheet_issues = validate_required_sheets(spreadsheet)
                        if sheet_issues:
                            raise SpreadsheetSetupError("; ".join(sheet_issues))
                        users_worksheet = spreadsheet.worksheet("Users")
                        has_owner = any(
                            str(row.get("role", "")).strip().casefold() == "owner"
                            for row in users_worksheet.get_all_records()
                        )
                    except Exception:
                        credentials_path.unlink(missing_ok=True)
                        raise
                    config_path = private_dir / "google_sheets.json"
                    temporary = config_path.with_suffix(".tmp")
                    temporary.write_text(json.dumps({
                        "credentials_path": str(credentials_path),
                        "spreadsheet_id": spreadsheet_id,
                        "setup_token_hash": hashlib.sha256(setup_token.encode()).hexdigest(),
                    }), encoding="utf-8")
                    temporary.replace(config_path)
                    os.environ.pop("ORDERSYS_SETUP_TOKEN", None)
                    _clear_google_sheets_caches()
                    if not has_owner:
                        request.session.flush()
                        request.session["owner_registration_required"] = True
                        return redirect("register")
                    return redirect("home")
                except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
                    error = str(exc)
                except Exception:
                    error = "連線驗證失敗。請確認 JSON、Sheet ID，以及 service account 已獲該試算表編輯權限。"

    return render(request, "accounts/google_sheets_setup.html", {
        "error": error,
        "success": success,
        "setup_enabled": bool(setup_token),
        "setup_token_reused": setup_token_reused,
        "configured": configured,
    })


@role_required("Owner")
@require_http_methods(["GET", "POST"])
def site_settings_view(request):
    error = None
    if request.method == "POST":
        user = authenticate_user(request.current_user["email"], request.POST.get("password", ""))
        if not user or user["role"] != "Owner" or str(user["user_id"]) != str(request.current_user["user_id"]):
            error = "密碼不正確，設定未變更。"
        else:
            private_dir = Path(settings.BASE_DIR) / ".private"
            private_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            config_path = private_dir / "google_sheets.json"
            old_config = _saved_config()
            old_environment_token = os.getenv("ORDERSYS_SETUP_TOKEN", "")
            old_token_hash = old_config.get("setup_token_hash")
            if not old_token_hash and old_environment_token:
                old_token_hash = hashlib.sha256(old_environment_token.encode()).hexdigest()
            os.environ.pop("ORDERSYS_SETUP_TOKEN", None)
            temporary = config_path.with_suffix(".tmp")
            temporary.write_text(json.dumps({
                "disabled": True,
                "setup_token_hash": old_token_hash,
            }), encoding="utf-8")
            temporary.replace(config_path)
            (private_dir / "service_account.json").unlink(missing_ok=True)
            _clear_google_sheets_caches()
            request.session.flush()
            return redirect("google_sheets_setup")
    return render(request, "accounts/site_settings.html", {"error": error})

@require_http_methods(["GET", "POST"])
def register_view(request):
    owner_registration_required = request.session.get(
        "owner_registration_required", False
    )
    if request.method == "POST":
        username = request.POST.get("username", "").strip()
        email = request.POST.get("email", "").strip()
        password = request.POST.get("password", "")
        confirm_password = request.POST.get("confirm_password", "")

        try:
            if password != confirm_password:
                raise ValueError("Passwords do not match.")
            if owner_registration_required:
                from google_sheets.client import get_records, get_worksheet
                users = get_records(get_worksheet("Users"))
                if any(
                    str(user.get("role", "")).strip().casefold() == "owner"
                    for user in users
                ):
                    request.session.pop("owner_registration_required", None)
                    return redirect("login")
                create_user(username, email, password, role="Owner")
                request.session.pop("owner_registration_required", None)
            else:
                create_user(username, email, password)
            return redirect("login")
        except ValueError as error:
            return render(request, "accounts/register.html", {
                "error": str(error),
                "owner_registration_required": owner_registration_required,
            })

    return render(request, "accounts/register.html", {
        "owner_registration_required": owner_registration_required,
    })



@require_http_methods(["GET", "POST"])
def login_view(request):

    def default_destination(user):
        if user["role"] == "Customer":
            return redirect("home")
        if user["role"] == "Admin":
            return redirect("admin_dashboard")
        if user["role"] == "Owner":
            return redirect("owner_dashboard")
        return redirect("home")

    def destination_after_login(user):
        next_url = request.POST.get("next") or request.GET.get("next", "")
        if not next_url or not url_has_allowed_host_and_scheme(
            next_url,
            allowed_hosts={request.get_host()},
            require_https=request.is_secure(),
        ):
            return default_destination(user)

        # Only the fixed React landing page may leave the Django namespace.
        if next_url == "/":
            return redirect("/")
        try:
            match = resolve(urlsplit(next_url).path)
        except Resolver404:
            return redirect("home")

        allowed_roles = getattr(match.func, "allowed_roles", None)
        if allowed_roles is not None and user["role"] not in allowed_roles:
            return redirect("home")
        return redirect(next_url)

    # 已登入使用者再次訪問登入頁時，自動導向自己的首頁
    user_id = request.session.get("user_id")

    if user_id:
        user = get_user_by_id(user_id)

        if user and request.session.get("token_version") == user["token_version"]:
            return destination_after_login(user)

        # Session 中的使用者不存在或帳號已停用
        request.session.flush()

    if request.method == "POST":
        email = request.POST.get("email", "").strip()
        password = request.POST.get("password", "")

        user = authenticate_user(email, password)

        if user:
            request.session.flush()
            request.session["user_id"] = user["user_id"]
            request.session["username"] = user["username"]
            request.session["role"] = user["role"]
            request.session["token_version"] = int(
                user.get("token_version", 0)
            )

            return destination_after_login(user)

        return render(request, "accounts/login.html", {
            "error": "Email 或密碼錯誤，或帳號角色設定不正確"
        })

    return render(request, "accounts/login.html")



@require_http_methods(["POST"])
def logout_view(request):
    request.session.flush()
    return redirect("home")


@require_http_methods(["GET", "POST"])
def rental_logout_view(request):
    # GET only displays confirmation; POST is protected by Django CSRF.
    if request.method == "POST":
        request.session.flush()
        return redirect("/")
    return render(request, "accounts/rental_logout.html")


def home_view(request):
    return render(request, "accounts/home.html")


def products_view(request):
    """Public product showcase; guests can browse without an account."""
    return render(request, "accounts/products.html")


@login_required
def cart_view(request):
    if request.current_user["role"] != "Customer":
        return redirect("home")
    return render(request, "accounts/cart.html")


cart_view.allowed_roles = ("Customer",)


@role_required("Customer", "Admin", "Owner")
@require_http_methods(["GET", "POST"])
def profile_view(request):
    user = request.current_user

    if request.method == "POST":
        old_password = request.POST.get("old_password", "")
        new_password = request.POST.get("new_password", "")
        confirm_password = request.POST.get("confirm_password", "")

        if new_password != confirm_password:
            return render(request, "accounts/profile.html", {
                "profile": user,
                "error": "兩次輸入的新密碼不一致。",
            })

        try:
            change_password(user["user_id"], old_password, new_password)
        except ValueError as error:
            return render(request, "accounts/profile.html", {
                "profile": user,
                "error": str(error),
            })

        request.session.flush()
        return render(request, "accounts/profile.html", {
            "profile": user,
            "success": "密碼修改成功，請使用新密碼重新登入。",
        })

    return render(request, "accounts/profile.html", {"profile": user})


@role_required("Admin", "Owner")
def admin_dashboard(request):
    if request.current_user["role"] == "Owner":
        dashboard_permissions = {
            "view_users": True,
            "view_rentals": True,
            "view_products_inventory": True,
            "view_logs": True,
        }
    else:
        dashboard_permissions = get_admin_permissions(
            request.current_user["user_id"], request.current_user["user_id"]
        )
    return render(request, "accounts/admin_dashboard.html", {
        "can_view_users": dashboard_permissions.get("view_users", False),
        "can_view_rentals": dashboard_permissions.get("view_rentals", False),
        "can_view_products_inventory": dashboard_permissions.get(
            "view_products_inventory", False
        ),
        "can_view_logs": dashboard_permissions.get("view_logs", False),
    })

@role_required("Owner")
def owner_dashboard(request):
    return render(request, "accounts/owner_dashboard.html")

@role_required("Admin", "Owner")
def user_management_view(request):
    try:
        users = get_all_users(request.current_user["user_id"])
    except PermissionError as error:
        return HttpResponseForbidden(str(error))

    admin_permissions = {}
    if request.current_user["role"] == "Admin":
        try:
            admin_permissions = get_admin_permissions(
                request.current_user["user_id"],
                request.current_user["user_id"],
            )
        except PermissionError:
            return HttpResponseForbidden("您沒有查看使用者的權限")

    # 取得並清除一次性操作成功訊息
    success_message = request.session.pop(
        "user_management_success",
        None
    )

    return render(
        request,
        "accounts/user_management.html",
        {
            "users": users,
            "success_message": success_message,
            "admin_permissions": admin_permissions,
            "is_owner": request.current_user["role"] == "Owner",
        }
    )

@role_required("Admin", "Owner")
@require_http_methods(["POST"])
def toggle_user_active_view(request, user_id):

    # 不允許自己停用自己的帳號
    if str(request.current_user["user_id"]) == str(user_id):
        return HttpResponseForbidden("不能停用自己的帳號。")

    action = request.POST.get("is_active", "").lower()

    if action not in ("true", "false"):
        return HttpResponseBadRequest("無效的帳號狀態。")

    try:
        set_user_active(
            user_id, action == "true", request.current_user["user_id"]
        )
    except PermissionError as e:
        return HttpResponseForbidden(str(e))
    except ValueError as e:
        return HttpResponseBadRequest(str(e))

    return redirect("user_management")

@role_required("Owner")
@require_http_methods(["POST"])
def change_user_role_view(request, user_id):

    # 不允許修改自己的角色
    if str(request.current_user["user_id"]) == str(user_id):
        return HttpResponseForbidden("不能修改自己的角色。")

    new_role = request.POST.get("new_role", "").strip()

    # 取得目前使用者資料
    users = get_all_users(request.current_user["user_id"])

    target_user = next(
        (
            user for user in users
            if str(user["user_id"]) == str(user_id)
        ),
        None
    )

    if target_user is None:
        return HttpResponseBadRequest("找不到指定的使用者。")

    old_role = target_user["role"]
    email = target_user["email"]

    # 如果新舊角色相同，不執行修改
    if new_role == old_role:
        return redirect("user_management")

    try:
        set_user_role(user_id, new_role, request.current_user["user_id"])

    except ValueError as e:
        return render(
            request,
            "accounts/user_management.html",
            {
                "users": get_all_users(request.current_user["user_id"]),
                "error": str(e)
            },
            status=400
        )

    # 儲存一次性成功訊息
    request.session["user_management_success"] = {
        "email": email,
        "old_role": old_role,
        "new_role": new_role
    }

    return redirect("user_management")

@role_required("Admin", "Owner")
@require_http_methods(["POST"])
def force_logout_view(request, user_id):

    # 不允許 Owner 強制登出自己
    if str(request.current_user["user_id"]) == str(user_id):
        return HttpResponseForbidden("不能強制登出自己的帳號。")

    try:
        increment_token_version(user_id, request.current_user["user_id"])

    except PermissionError as e:
        return HttpResponseForbidden(str(e))

    except ValueError as e:
        return HttpResponseBadRequest(str(e))

    return redirect("user_management")


@role_required("Owner")
@require_http_methods(["GET", "POST"])
def admin_permissions_view(request, user_id):
    if request.method == "POST":
        permission_keys = request.POST.getlist("permissions")
        try:
            set_admin_permissions(
                user_id, permission_keys,
                request.current_user["user_id"]
            )
        except PermissionError as error:
            return HttpResponseForbidden(str(error))
        except ValueError as error:
            return HttpResponseBadRequest(str(error))
        next_url = request.POST.get("next", "")
        if next_url and url_has_allowed_host_and_scheme(
            next_url,
            allowed_hosts={request.get_host()},
            require_https=request.is_secure(),
        ):
            request.session.pop("admin_permissions_updated", None)
            return redirect(next_url)
        request.session["admin_permissions_updated"] = True
        return redirect("admin_permissions", user_id=user_id)

    try:
        target = next(
            (user for user in get_all_users(request.current_user["user_id"])
             if str(user["user_id"]) == str(user_id)),
            None,
        )
        if not target or target["role"] != "Admin":
            return HttpResponseBadRequest("指定帳號不是 Admin")
        permissions = get_admin_permissions(
            user_id, request.current_user["user_id"]
        )
    except (PermissionError, ValueError) as error:
        return HttpResponseBadRequest(str(error))

    groups = []
    for group in ADMIN_PERMISSION_GROUPS:
        groups.append({
            "key": group["key"],
            "label": group["label"],
            "primary_label": group["primary_label"],
            "permission_key": group["permission_key"],
            "granted": permissions[group["permission_key"]],
            "secondary": [
                {"key": key, "label": label, "granted": permissions[key]}
                for key, label in group["secondary"]
            ],
        })
    return render(request, "accounts/admin_permissions.html", {
        "admin_user": target,
        "permission_groups": groups,
        "success": request.session.pop("admin_permissions_updated", False),
    })


FEATURE_PAGES = {
    "rentals": {
        "title": "租借系統",
        "main_permission": "view_rentals",
        "actions": (
            ("edit_rentals", "修改租借", "edit_rentals"),
            ("confirm_rentals", "確認租借", "view_rentals"),
            ("checkout_rentals", "辦理器材借出", "checkout_rentals"),
            ("cancel_rentals", "處理租借取消", "cancel_rentals"),
            ("return_rentals", "辦理器材歸還", "return_rentals"),
        ),
    },
    "products-inventory": {
        "title": "器材管理",
        "main_permission": "view_products_inventory",
        "actions": (
            ("manage_equipment", "管理器材", "manage_equipment"),
            ("update_equipment", "更新器材", "update_equipment"),
        ),
    },
    "logs": {
        "title": "日誌查詢",
        "main_permission": "view_logs",
        "actions": (),
    },
}


@role_required("Admin", "Owner")
@require_http_methods(["GET", "POST"])
def feature_page_view(request, feature):
    page = FEATURE_PAGES.get(feature)
    if page is None:
        return HttpResponseBadRequest("未知的測試頁面")

    actor_id = request.current_user["user_id"]
    try:
        if request.method == "GET":
            require_admin_permission(actor_id, page["main_permission"])
            message = None
        else:
            action_key = request.POST.get("action", "")
            allowed_actions = {
                key: (label, permission_key)
                for key, label, permission_key in page["actions"]
            }
            if action_key not in allowed_actions:
                return HttpResponseBadRequest("未知的測試操作")
            label, permission_key = allowed_actions[action_key]
            require_admin_permission(actor_id, permission_key)
            message = f"已通過「{label}」權限檢查。"
    except PermissionError as error:
        return HttpResponseForbidden(str(error))

    actions = []
    for key, label, permission_key in page["actions"]:
        try:
            require_admin_permission(actor_id, permission_key)
            allowed = True
        except PermissionError:
            allowed = False
        actions.append({"key": key, "label": label, "allowed": allowed})

    return render(request, "accounts/feature_page.html", {
        "feature": feature,
        "title": page["title"],
        "actions": actions,
        "message": message,
    })

@role_required("Customer", "Admin", "Owner")
@require_http_methods(["GET", "POST"])
def change_password_view(request):

    if request.method == "POST":

        old_password = request.POST.get("old_password", "")
        new_password = request.POST.get("new_password", "")
        confirm_password = request.POST.get("confirm_password", "")

        # 確認兩次新密碼是否一致
        if new_password != confirm_password:
            return render(
                request,
                "accounts/change_password.html",
                {"error": "兩次輸入的新密碼不一致。"}
            )

        try:
            change_password(
                request.current_user["user_id"],
                old_password,
                new_password
            )

        except ValueError as e:
            return render(
                request,
                "accounts/change_password.html",
                {"error": str(e)}
            )

        # 修改成功，清除目前登入狀態
        request.session.flush()

        return render(
            request,
            "accounts/change_password.html",
            {"success": "密碼修改成功，請使用新密碼重新登入。"}
        )

    return render(
        request,
        "accounts/change_password.html"
    )

@require_http_methods(["GET", "POST"])
def forgot_password_view(request):

    if request.method == "POST":

        email = request.POST.get("email", "").strip()

        user = _find_user_by_email(email)

        if user:
            is_active = str(
                user.get("is_active", "")
            ).strip().lower()

            if is_active in ("true", "1", "yes"):

                raw_token = create_password_reset_token(
                    user["user_id"]
                )

                if raw_token:
                    reset_url = request.build_absolute_uri(
                        reverse(
                            "reset_password",
                            kwargs={"token": raw_token}
                        )
                    )

                    send_mail(
                        subject="OrderSys 密碼重設通知",
                        message=(
                            "您好，\n\n"
                            "我們收到您的密碼重設請求。\n"
                            "請點擊以下連結重設密碼：\n\n"
                            f"{reset_url}\n\n"
                            "此連結將於 15 分鐘後失效。\n"
                            "如果您沒有提出此請求，請忽略此郵件。"
                        ),
                        from_email=None,
                        recipient_list=[email],
                    )

        # 無論 Email 是否存在，都顯示相同訊息
        return render(
            request,
            "accounts/forgot_password.html",
            {
                "success": (
                    "如果此 Email 對應有效帳號，"
                    "系統將提供密碼重設連結。"
                )
            }
        )

    return render(
        request,
        "accounts/forgot_password.html"
    )

@require_http_methods(["GET", "POST"])
def reset_password_view(request, token):

    # GET：檢查 Token 是否有效
    if request.method == "GET":
        user_id = verify_password_reset_token(token)

        if not user_id:
            return render(
                request,
                "accounts/reset_password.html",
                {"error": "重設連結已失效，請重新申請。"}
            )

        return render(
            request,
            "accounts/reset_password.html"
        )

    # POST：處理新密碼
    new_password = request.POST.get("new_password", "")
    confirm_password = request.POST.get("confirm_password", "")

    if new_password != confirm_password:
        return render(
            request,
            "accounts/reset_password.html",
            {"error": "兩次輸入的密碼不一致。"}
        )

    try:
        reset_password_with_token(token, new_password)

    except ValueError as e:
        return render(
            request,
            "accounts/reset_password.html",
            {"error": str(e)}
        )

    return render(
        request,
        "accounts/reset_password.html",
        {"success": "密碼重設成功，請使用新密碼登入。"}
    )
