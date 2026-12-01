import os
import json
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache
from pathlib import Path

import gspread


_request_record_cache = ContextVar("google_sheets_request_cache", default=None)
_CONFIG_PATH = Path(__file__).resolve().parent.parent / ".private" / "google_sheets.json"


def _saved_config():
    try:
        return json.loads(_CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _configuration_disabled():
    return _saved_config().get("disabled", False)


def _get_credentials_path():
    """Return the configured service account file path or explain the setup error."""
    config = _saved_config()
    value = None if config.get("disabled") else (
        config.get("credentials_path") or os.getenv("GOOGLE_APPLICATION_CREDENTIALS")
    )
    if not value or not value.strip():
        raise EnvironmentError(
            "未設定 GOOGLE_APPLICATION_CREDENTIALS。請將它設為 Google Service "
            "Account JSON 憑證檔案的完整路徑。"
        )

    path = Path(value.strip()).expanduser()
    if not path.is_file():
        raise FileNotFoundError(
            "找不到 GOOGLE_APPLICATION_CREDENTIALS 指定的憑證檔案："
            f"{path}。請確認環境變數指向存在的 JSON 檔案。"
        )
    return path


def _get_spreadsheet_id():
    """Return the configured spreadsheet ID or explain the setup error."""
    config = _saved_config()
    spreadsheet_id = None if config.get("disabled") else (
        config.get("spreadsheet_id") or os.getenv("GOOGLE_SHEETS_ID")
    )
    if not spreadsheet_id or not spreadsheet_id.strip():
        raise EnvironmentError(
            "未設定 GOOGLE_SHEETS_ID。請將它設為自己 Google Spreadsheet 的 ID。"
        )
    return spreadsheet_id.strip()


@lru_cache(maxsize=1)
def get_google_client():
    """建立 Google Sheets API 用戶端。"""
    credentials_path = _get_credentials_path()
    return gspread.service_account(filename=str(credentials_path))


@lru_cache(maxsize=1)
def get_spreadsheet():
    """取得環境變數指定的 Google 試算表。"""
    spreadsheet_id = _get_spreadsheet_id()
    client = get_google_client()
    return client.open_by_key(spreadsheet_id)


@lru_cache(maxsize=16)
def get_worksheet(sheet_name):
    """依工作表名稱取得工作表。"""
    spreadsheet = get_spreadsheet()
    return spreadsheet.worksheet(sheet_name)


@contextmanager
def request_sheet_cache():
    """Reuse each worksheet's read snapshot during one HTTP request."""
    token = _request_record_cache.set({})
    try:
        yield
    finally:
        _request_record_cache.reset(token)


def get_records(worksheet):
    """Read worksheet rows once per request, while keeping other calls fresh."""
    cache = _request_record_cache.get()
    if cache is None:
        return worksheet.get_all_records()

    key = (worksheet.spreadsheet.id, worksheet.id)
    if key not in cache:
        cache[key] = worksheet.get_all_records()
    return cache[key]
