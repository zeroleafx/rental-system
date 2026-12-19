
import secrets
import hashlib

from datetime import datetime, timedelta, timezone
from uuid import uuid4

from django.contrib.auth.hashers import make_password, check_password
from django.utils.timezone import now

from google_sheets.client import get_worksheet, get_records


ADMIN_PERMISSION_GROUPS = (
    {
        "key": "users",
        "label": "主要權限：進入使用者管理",
        "permission_key": "view_users",
        "primary_label": "允許進入使用者管理",
        "secondary": (
            ("toggle_user_active", "啟用或停用使用者"),
            ("force_logout", "強制登出使用者"),
        ),
    },
    {
        "key": "rentals",
        "label": "主要權限：進入租借系統",
        "permission_key": "view_rentals",
        "primary_label": "允許進入租借系統",
        "secondary": (
            ("edit_rentals", "修改租借"),
            ("checkout_rentals", "辦理器材借出"),
            ("cancel_rentals", "處理租借取消"),
            ("return_rentals", "辦理器材歸還"),
        ),
    },
    {
        "key": "products_inventory",
        "label": "主要權限：進入器材管理系統",
        "permission_key": "view_products_inventory",
        "primary_label": "允許查看器材",
        "secondary": (
            ("manage_equipment", "管理器材"),
            ("update_equipment", "更新器材"),
        ),
    },
    {
        "key": "risks",
        "label": "主要權限：進入異常管理",
        "permission_key": "view_risks",
        "primary_label": "允許查看警示",
        "secondary": (("manage_risks", "處理警示"),),
    },
    {
        "key": "logs",
        "label": "主要權限：進入日誌查詢",
        "permission_key": "view_logs",
        "primary_label": "允許進入日誌查詢",
        "secondary": (),
    },
    {
        "key": "support",
        "label": "主要權限：處理客服對話",
        "permission_key": "handle_support",
        "primary_label": "允許回覆顧客的真人客服對話",
        "secondary": (),
    },
)

ADMIN_PERMISSION_LABELS = {
    permission_key: label
    for group in ADMIN_PERMISSION_GROUPS
    for permission_key, label in (
        ((group["permission_key"], group["label"]),) + group["secondary"]
    )
}
# Granted to every Admin until an Owner saves an explicit FALSE for them.
ADMIN_DEFAULT_PERMISSIONS = frozenset({"handle_support"})
ADMIN_PERMISSION_PARENTS = {
    permission_key: group["permission_key"]
    for group in ADMIN_PERMISSION_GROUPS
    for permission_key, _ in group["secondary"]
}


def _active_flag(value):
    return str(value).strip().lower() in ("true", "1", "yes")


def _find_user_record(user_id):
    worksheet = get_worksheet("Users")
    for row_number, user in enumerate(get_records(worksheet), start=2):
        if str(user.get("user_id", "")) == str(user_id):
            return worksheet, row_number, user
    return None, None, None


def require_admin_permission(actor_id, permission_key):
    """Raise PermissionError unless an Owner or authorized Admin may act."""
    if permission_key not in ADMIN_PERMISSION_LABELS:
        raise ValueError("未知的管理員權限")

    _, _, actor = _find_user_record(actor_id)
    if not actor or not _active_flag(actor.get("is_active", "")):
        raise PermissionError("操作者帳號不存在或未啟用")

    role = str(actor.get("role", "")).strip()
    if role == "Owner":
        return True
    if role != "Admin":
        raise PermissionError("此操作僅限 Owner 或具備權限的 Admin")

    sheet = get_worksheet("AdminPermissions")
    stored = {key: True for key in ADMIN_DEFAULT_PERMISSIONS}
    for row in get_records(sheet):
        if str(row.get("admin_user_id", "")) == str(actor_id):
            stored[str(row.get("permission_key", ""))] = _active_flag(row.get("is_granted", ""))
    grants = {key for key, granted in stored.items() if granted}
    parent_key = ADMIN_PERMISSION_PARENTS.get(permission_key)
    if parent_key and parent_key not in grants:
        raise PermissionError("您沒有進入此功能的主要權限")
    if permission_key not in grants:
        raise PermissionError("您沒有執行此操作的權限")
    return True


def get_admin_permissions(admin_user_id, actor_id):
    """Return an Owner-managed Admin's grants, or an Admin's own grants."""
    _, _, actor = _find_user_record(actor_id)
    if not actor or not _active_flag(actor.get("is_active", "")):
        raise PermissionError("操作者帳號不存在或未啟用")
    role = str(actor.get("role", "")).strip()
    if role != "Owner" and not (
        role == "Admin" and str(actor_id) == str(admin_user_id)
    ):
        raise PermissionError("無權查看此管理員的權限")
    _, _, target = _find_user_record(admin_user_id)
    if not target or str(target.get("role", "")).strip() != "Admin":
        raise ValueError("指定帳號不是 Admin")

    sheet = get_worksheet("AdminPermissions")
    granted = {
        key: key in ADMIN_DEFAULT_PERMISSIONS for key in ADMIN_PERMISSION_LABELS
    }
    for row in get_records(sheet):
        if str(row.get("admin_user_id", "")) == str(admin_user_id):
            key = str(row.get("permission_key", ""))
            if key in granted:
                granted[key] = _active_flag(row.get("is_granted", ""))
    return granted


def _require_owner(actor_id):
    _, _, actor = _find_user_record(actor_id)
    if (not actor or not _active_flag(actor.get("is_active", ""))
            or str(actor.get("role", "")).strip() != "Owner"):
        raise PermissionError("只有 Owner 可以管理管理員權限")


def set_admin_permissions(admin_user_id, permission_keys, actor_id):
    """Replace all grants for an Admin after Owner and hierarchy checks."""
    _require_owner(actor_id)
    granted = set(permission_keys)
    unknown = granted - set(ADMIN_PERMISSION_LABELS)
    if unknown:
        raise ValueError("包含未知的管理員權限")
    for child_key, parent_key in ADMIN_PERMISSION_PARENTS.items():
        if child_key in granted and parent_key not in granted:
            raise ValueError("授予次要權限前，必須先授予對應的主要權限")

    _, _, target = _find_user_record(admin_user_id)
    if not target or str(target.get("role", "")).strip() != "Admin":
        raise ValueError("只能修改 Admin 帳號的權限")

    sheet = get_worksheet("AdminPermissions")
    records = get_records(sheet)
    # Remove duplicate records for this Admin from bottom to top so row
    # positions for the remaining batch update stay stable.
    seen = set()
    for row_number in range(len(records), 0, -1):
        row = records[row_number - 1]
        if str(row.get("admin_user_id", "")) != str(admin_user_id):
            continue
        key = str(row.get("permission_key", ""))
        if key in seen:
            sheet.delete_rows(row_number + 1)
        else:
            seen.add(key)

    records = get_records(sheet)
    row_by_key = {
        str(row.get("permission_key", "")): row_number
        for row_number, row in enumerate(records, start=2)
        if str(row.get("admin_user_id", "")) == str(admin_user_id)
    }
    updated_at = datetime.now(timezone.utc).isoformat()
    updates = []
    new_rows = []
    for key in ADMIN_PERMISSION_LABELS:
        values = [[str(admin_user_id), key, key in granted,
                   str(actor_id), updated_at]]
        if key in row_by_key:
            row_number = row_by_key[key]
            updates.append({
                "range": f"A{row_number}:E{row_number}",
                "values": values,
            })
        else:
            new_rows.append(values[0])
    if updates:
        sheet.batch_update(updates, value_input_option="RAW")
    if new_rows:
        sheet.append_rows(new_rows, value_input_option="RAW")
    return True


def set_admin_permission(admin_user_id, permission_key, is_granted, actor_id):
    """Compatibility helper that applies one change through the bulk path."""
    if permission_key not in ADMIN_PERMISSION_LABELS:
        raise ValueError("未知的管理員權限")
    if not isinstance(is_granted, bool):
        raise ValueError("權限狀態無效")
    current = get_admin_permissions(admin_user_id, actor_id)
    selected = {key for key, value in current.items() if value}
    if is_granted:
        selected.add(permission_key)
    else:
        selected.discard(permission_key)
        for child_key, parent_key in ADMIN_PERMISSION_PARENTS.items():
            if parent_key == permission_key:
                selected.discard(child_key)
    return set_admin_permissions(admin_user_id, selected, actor_id)


def _find_user_by_email(email):
    """
    根據 Email 尋找使用者。
    找不到則回傳 None。
    """
    worksheet = get_worksheet("Users")

    email = email.strip().casefold()
    users = get_records(worksheet)

    for user in users:
        stored_email = str(user.get("email", "")).strip().casefold()

        if stored_email == email:
            return user

    return None


def create_user(username, email, password, role="Customer"):
    """
    建立新使用者。一般註冊建立 Customer；初始安裝流程可建立第一位 Owner。
    """

    username = username.strip()
    email = email.strip().casefold()

    # 基本資料檢查
    if not username or not email or not password:
        raise ValueError("所有欄位都必須填寫")
    if role not in ("Customer", "Owner"):
        raise ValueError("無效的使用者角色")

    if role == "Owner":
        existing_users = get_records(get_worksheet("Users"))
        if any(
            str(user.get("role", "")).strip().casefold() == "owner"
            for user in existing_users
        ):
            raise ValueError("Owner 帳號已存在")

    # 檢查 Email 是否重複
    if _find_user_by_email(email):
        raise ValueError("此 Email 已經註冊")

    # 建立使用者資料
    user = {
        "user_id": str(uuid4()),
        "username": username,
        "email": email,
        "password_hash": make_password(password),
        "role": role,
        "is_active": True,
        "token_version": 0,
        "created_at": datetime.now(timezone.utc).isoformat()
    }

    # 寫入 Google Sheets
    worksheet = get_worksheet("Users")

    worksheet.append_row(
        [
            user["user_id"],
            user["username"],
            user["email"],
            user["password_hash"],
            user["role"],
            user["is_active"],
            user["token_version"],
            user["created_at"]
        ],
        value_input_option="RAW"
    )

    # 不將密碼雜湊值回傳給呼叫端
    return {
        key: value
        for key, value in user.items()
        if key != "password_hash"
    }


def authenticate_user(email, password):
    """
    驗證使用者 Email 與密碼。
    成功回傳使用者資料，失敗回傳 None。
    """

    if not email or not password:
        return None

    user = _find_user_by_email(email)

    if not user:
        return None

    # 確認帳號是否啟用
    is_active = str(user.get("is_active", "")).strip().lower()

    if is_active not in ("true", "1", "yes"):
        return None

    # 驗證密碼
    password_hash = user.get("password_hash", "")

    if not check_password(password, password_hash):
        return None

    # 不回傳密碼雜湊值
    return {
        key: value
        for key, value in user.items()
        if key != "password_hash"
    }


def get_user_by_id(user_id):
    worksheet = get_worksheet("Users")
    users = get_records(worksheet)

    for user in users:
        if str(user.get("user_id")) == str(user_id):
            is_active = str(user.get("is_active", "")).strip().lower()

            if is_active not in ("true", "1", "yes"):
                return None

            return {
                "user_id": user.get("user_id"),
                "username": user.get("username"),
                "email": user.get("email"),
                "role": user.get("role"),
                "is_active": True,
                "token_version": int(user.get("token_version", 0)),
                "created_at": user.get("created_at"),
            }

    return None

def get_all_users(actor_id):
    """
    取得所有使用者資料。
    不回傳密碼雜湊值。
    """
    require_admin_permission(actor_id, "view_users")
    worksheet = get_worksheet("Users")
    users = get_records(worksheet)

    result = []

    for user in users:
        result.append({
            "user_id": user.get("user_id", ""),
            "username": user.get("username", ""),
            "email": user.get("email", ""),
            "role": user.get("role", ""),
            "is_active": str(
                user.get("is_active", "")
            ).strip().lower() in ("true", "1", "yes"),
            "created_at": user.get("created_at", "")
        })

    return result

def set_user_active(user_id, is_active, actor_id):
    """
    修改指定使用者的啟用狀態。
    is_active=True：啟用
    is_active=False：停用
    """
    require_admin_permission(actor_id, "toggle_user_active")
    _, _, target = _find_user_record(user_id)
    _, _, actor = _find_user_record(actor_id)
    if not target:
        raise ValueError("找不到指定使用者")
    if (str(actor.get("role", "")).strip() == "Admin"
            and str(target.get("role", "")).strip() == "Owner"):
        raise PermissionError("Admin 不得操作 Owner 帳號")
    worksheet = get_worksheet("Users")
    users = get_records(worksheet)

    for row_number, user in enumerate(users, start=2):
        if str(user.get("user_id", "")) == str(user_id):

            worksheet.update_cell(
                row_number,
                6,
                bool(is_active)
            )

            return True

    raise ValueError("找不到指定的使用者")

def set_user_role(user_id, new_role, actor_id):
    """
    修改指定使用者的角色。
    允許角色：Customer、Admin、Owner。
    並保護最後一位有效 Owner。
    """

    _require_owner(actor_id)
    allowed_roles = ("Customer", "Admin", "Owner")

    # 檢查角色是否合法
    if new_role not in allowed_roles:
        raise ValueError("無效的使用者角色")

    worksheet = get_worksheet("Users")
    users = get_records(worksheet)

    target_user = None
    target_row = None

    # 尋找指定使用者
    for row_number, user in enumerate(users, start=2):
        if str(user.get("user_id", "")) == str(user_id):
            target_user = user
            target_row = row_number
            break

    if target_user is None:
        raise ValueError("找不到指定的使用者")

    old_role = str(target_user.get("role", "")).strip()

    # 角色沒有改變，不需要更新
    if old_role == new_role:
        return True

    if old_role == "Admin" and new_role != "Admin":
        permissions_sheet = get_worksheet("AdminPermissions")
        for row_number, permission in enumerate(
            get_records(permissions_sheet), start=2
        ):
            if str(permission.get("admin_user_id", "")) == str(user_id):
                permissions_sheet.update_cell(row_number, 3, False)

    # 判斷目標使用者是否為有效帳號
    is_active = str(
        target_user.get("is_active", "")
    ).strip().lower() in ("true", "1", "yes")

    # 不允許降級最後一位有效 Owner
    if old_role == "Owner" and new_role != "Owner" and is_active:

        active_owner_count = 0

        for user in users:
            role = str(user.get("role", "")).strip()
            active = str(
                user.get("is_active", "")
            ).strip().lower() in ("true", "1", "yes")

            if role == "Owner" and active:
                active_owner_count += 1

        if active_owner_count <= 1:
            raise ValueError("不能降級最後一位有效 Owner")

    # Google Sheets E 欄是 role
    worksheet.update_cell(
        target_row,
        5,
        new_role
    )

    return True

def increment_token_version(user_id, actor_id):
    """
    增加指定使用者的 token_version。
    增加後，該使用者原本的 Session 將會失效。
    """
    require_admin_permission(actor_id, "force_logout")
    _, _, target = _find_user_record(user_id)
    _, _, actor = _find_user_record(actor_id)
    if not target:
        raise ValueError("找不到指定使用者")
    if (str(actor.get("role", "")).strip() == "Admin"
            and str(target.get("role", "")).strip() == "Owner"):
        raise PermissionError("Admin 不得操作 Owner 帳號")
    worksheet = get_worksheet("Users")
    users = get_records(worksheet)

    for row_number, user in enumerate(users, start=2):
        if str(user.get("user_id")) == str(user_id):

            current_version = int(
                user.get("token_version", 0)
            )

            new_version = current_version + 1

            # G 欄是 token_version
            worksheet.update_cell(
                row_number, 7, new_version
            )

            return new_version

    raise ValueError("找不到指定的使用者。")

#password
def change_password(user_id, old_password, new_password):
    """
    修改使用者密碼。
    修改成功後增加 token_version，
    使原本的登入 Session 失效。
    """

    if not old_password or not new_password:
        raise ValueError("密碼欄位不可為空。")

    if len(new_password) < 8:
        raise ValueError("新密碼至少需要 8 個字元。")

    if old_password == new_password:
        raise ValueError("新密碼不可與舊密碼相同。")

    worksheet = get_worksheet("Users")
    users = get_records(worksheet)

    for row_number, user in enumerate(users, start=2):

        if str(user.get("user_id")) != str(user_id):
            continue

        # 檢查目前密碼
        password_hash = user.get("password_hash", "")

        if not check_password(old_password, password_hash):
            raise ValueError("目前密碼錯誤。")

        # 計算新的版本號
        current_version = int(
            user.get("token_version", 0)
        )
        new_version = current_version + 1

        # 產生新的密碼雜湊
        new_password_hash = make_password(new_password)

        # 同時更新 D 欄密碼及 G 欄版本號
        worksheet.batch_update([
            {
                "range": f"D{row_number}",
                "values": [[new_password_hash]]
            },
            {
                "range": f"G{row_number}",
                "values": [[new_version]]
            }
        ])

        return True

    raise ValueError("找不到指定的使用者。")

def create_password_reset_token(user_id):
    """
    建立密碼重設 Token，並儲存雜湊值。
    Token 有效期限為 15 分鐘。
    """

    users_sheet = get_worksheet("Users")
    users = get_records(users_sheet)

    # 確認使用者存在且啟用
    target_user = None

    for user in users:
        if str(user.get("user_id")) == str(user_id):
            is_active = str(
                user.get("is_active", "")
            ).strip().lower()

            if is_active not in ("true", "1", "yes"):
                return None

            target_user = user
            break

    if target_user is None:
        return None

    worksheet = get_worksheet("PasswordResetTokens")
    records = get_records(worksheet)

    # 讓該使用者之前尚未使用的 Token 失效
    for row_number, record in enumerate(records, start=2):
        if (
            str(record.get("user_id")) == str(user_id)
            and str(record.get("is_used", "")).lower()
            not in ("true", "1", "yes")
        ):
            worksheet.update_cell(row_number, 6, True)

    # 產生安全隨機 Token
    raw_token = secrets.token_urlsafe(32)

    # 儲存 SHA-256 雜湊值，不儲存原始 Token
    token_hash = hashlib.sha256(
        raw_token.encode("utf-8")
    ).hexdigest()


    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(minutes=15)

    worksheet.append_row(
        [
            str(uuid4()),
            str(user_id),
            token_hash,
            now.isoformat(),
            expires_at.isoformat(),
            False
        ],
        value_input_option="RAW"
    )

    # 只有原始 Token 會交給寄信功能
    return raw_token

def verify_password_reset_token(raw_token):
    """
    驗證密碼重設 Token。
    成功回傳 user_id，失敗回傳 None。
    """

    if not raw_token:
        return None

    token_hash = hashlib.sha256(
        raw_token.encode("utf-8")
    ).hexdigest()



    worksheet = get_worksheet("PasswordResetTokens")
    records = get_records(worksheet)

    now = datetime.now(timezone.utc)


    for record in records:

        stored_hash = str(
            record.get("token_hash", "")
        ).strip()


        if stored_hash != token_hash:
            continue


        is_used = str(
            record.get("is_used", "")
        ).strip().lower()

        if is_used in ("true", "1", "yes"):
            return None

        try:
            expires_at = datetime.fromisoformat(
                record["expires_at"]
            )

            if expires_at.tzinfo is None:
                expires_at = expires_at.replace(
                    tzinfo=timezone.utc
                )

        except (ValueError, TypeError, KeyError):
            return None

        if now >= expires_at:
            return None

        return record.get("user_id")

    return None

def mark_password_reset_token_used(raw_token):
    """
    將已使用的 Token 標記為失效。
    """

    token_hash = hashlib.sha256(
        raw_token.encode("utf-8")
    ).hexdigest()

    worksheet = get_worksheet("PasswordResetTokens")
    records = get_records(worksheet)

    for row_number, record in enumerate(records, start=2):

        if record.get("token_hash") == token_hash:

            is_used = str(
                record.get("is_used", "")
            ).strip().lower()

            if is_used in ("true", "1", "yes"):
                raise ValueError("此重設連結已經使用。")

            worksheet.update_cell(
                row_number, 6, True
            )

            return True

    raise ValueError("無效的密碼重設 Token。")

def reset_password_with_token(raw_token, new_password):
    """
    使用有效的重設 Token 修改密碼。
    成功後將 Token 標記為已使用，並增加 token_version。
    """

    # 1. 檢查新密碼長度
    if len(new_password) < 8:
        raise ValueError("新密碼至少需要 8 個字元。")

    # 2. 計算 Token 雜湊
    token_hash = hashlib.sha256(
        raw_token.encode("utf-8")
    ).hexdigest()

    # 3. 取得工作表
    token_sheet = get_worksheet("PasswordResetTokens")
    user_sheet = get_worksheet("Users")

    token_records = get_records(token_sheet)
    user_records = get_records(user_sheet)

    # 4. 尋找 Token
    token_row = None
    token_data = None

    for row_number, record in enumerate(token_records, start=2):
        if record.get("token_hash") == token_hash:
            token_row = row_number
            token_data = record
            break

    if token_data is None:
        raise ValueError("重設連結不存在或無效。")

    # 5. 確認 Token 尚未使用
    is_used = str(
        token_data.get("is_used", "")
    ).strip().lower()

    if is_used in ("true", "1", "yes"):
        raise ValueError("此重設連結已經使用過。")

    # 6. 確認 Token 是否過期
    expires_at = datetime.fromisoformat(
        str(token_data["expires_at"])
    )

    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(
            tzinfo=timezone.utc
        )

    if datetime.now(timezone.utc) >= expires_at:
        raise ValueError("重設連結已過期，請重新申請。")

    # 7. 尋找使用者
    user_id = str(token_data["user_id"])

    user_row = None
    user_data = None

    for row_number, record in enumerate(user_records, start=2):
        if str(record.get("user_id")) == user_id:
            user_row = row_number
            user_data = record
            break

    if user_data is None:
        raise ValueError("找不到對應的使用者。")

    # 8. 確認帳號是否啟用
    is_active = str(
        user_data.get("is_active", "")
    ).strip().lower()

    if is_active not in ("true", "1", "yes"):
        raise ValueError("此帳號目前未啟用。")

    # 9. 防止使用者設定與原密碼相同的新密碼
    if check_password(
        new_password,
        user_data["password_hash"]
    ):
        raise ValueError("新密碼不能與原密碼相同。")

    # 10. 先將 Token 標記為已使用
    # 避免密碼更新失敗時，Token 還能再次使用
    token_sheet.update_cell(token_row, 6, True)

    # 11. 產生新的密碼雜湊
    new_password_hash = make_password(new_password)

    # 12. 增加 token_version
    try:
        current_version = int(
            user_data.get("token_version", 0) or 0
        )
    except (ValueError, TypeError):
        raise ValueError("使用者的 token_version 資料異常。")

    new_version = current_version + 1

    # 13. 更新 Users 工作表
    user_sheet.batch_update(
        [
            {
                "range": f"D{user_row}",
                "values": [[new_password_hash]]
            },
            {
                "range": f"G{user_row}",
                "values": [[new_version]]
            }
        ],
        value_input_option="RAW"
    )

    return True
