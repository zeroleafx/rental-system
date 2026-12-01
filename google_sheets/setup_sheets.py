
from google_sheets.client import get_spreadsheet


def setup_users_sheet():
    spreadsheet = get_spreadsheet()

    sheet_name = "Users"

    headers = [
        "user_id",
        "username",
        "email",
        "password_hash",
        "role",
        "is_active",
        "token_version",
        "created_at"
    ]

    # 檢查 Users 工作表是否存在
    try:
        worksheet = spreadsheet.worksheet(sheet_name)
        print("Users 工作表已存在")

    except Exception as error:
        # 只在工作表不存在時建立
        if "WorksheetNotFound" not in type(error).__name__:
            raise

        worksheet = spreadsheet.add_worksheet(
            title=sheet_name,
            rows=1000,
            cols=len(headers)
        )

        print("已建立 Users 工作表")

    # 如果第一列沒有資料，才寫入欄位名稱
    if not worksheet.row_values(1):
        worksheet.append_row(headers)
        print("已建立 Users 欄位")

    else:
        print("Users 欄位已存在，不進行覆寫")

    print("Users 工作表初始化完成！")


def setup_admin_permissions_sheet():
    spreadsheet = get_spreadsheet()
    sheet_name = "AdminPermissions"
    headers = [
        "admin_user_id",
        "permission_key",
        "is_granted",
        "updated_by",
        "updated_at",
    ]

    try:
        worksheet = spreadsheet.worksheet(sheet_name)
        print("AdminPermissions 工作表已存在")
    except Exception as error:
        if "WorksheetNotFound" not in type(error).__name__:
            raise
        worksheet = spreadsheet.add_worksheet(
            title=sheet_name, rows=1000, cols=len(headers)
        )
        print("已建立 AdminPermissions 工作表")

    if not worksheet.row_values(1):
        worksheet.append_row(headers)
        print("已建立 AdminPermissions 欄位")


def setup_password_reset_tokens_sheet():
    spreadsheet = get_spreadsheet()
    sheet_name = "PasswordResetTokens"
    headers = [
        "token_id",
        "user_id",
        "token_hash",
        "created_at",
        "expires_at",
        "is_used",
    ]

    try:
        worksheet = spreadsheet.worksheet(sheet_name)
        print("PasswordResetTokens 工作表已存在")
    except Exception as error:
        if "WorksheetNotFound" not in type(error).__name__:
            raise
        worksheet = spreadsheet.add_worksheet(
            title=sheet_name, rows=1000, cols=len(headers)
        )
        print("已建立 PasswordResetTokens 工作表")

    if not worksheet.row_values(1):
        worksheet.append_row(headers)
        print("已建立 PasswordResetTokens 欄位")
    else:
        print("PasswordResetTokens 欄位已存在，不進行覆寫")


if __name__ == "__main__":
    setup_users_sheet()
    setup_admin_permissions_sheet()
    setup_password_reset_tokens_sheet()
