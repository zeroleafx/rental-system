"""Private read-only identity contract for the rental service."""
import os
import re
from secrets import compare_digest

from django.http import JsonResponse
from django.views.decorators.http import require_GET
from google.auth.exceptions import GoogleAuthError
from gspread.exceptions import GSpreadException
from requests.exceptions import RequestException

from accounts.middleware import GoogleSheetsSetupMiddleware
from accounts.services import (
    ADMIN_PERMISSION_PARENTS,
    _active_flag,
    _find_user_record,
    get_admin_permissions,
)
from google_sheets.client import request_sheet_cache

TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]{32,128}")
RENTAL_PERMISSIONS = (
    "view_rentals", "checkout_rentals", "return_rentals", "cancel_rentals",
    "view_products_inventory", "manage_equipment", "update_equipment",
    "view_risks", "manage_risks", "handle_support",
)


def response(payload, status=200):
    result = JsonResponse(payload, status=status)
    result["Cache-Control"] = "no-store"
    return result


def parse_version(value):
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, str) and value.isascii() and value.isdecimal():
        return int(value)
    raise ValueError("Invalid session version")


@require_GET
def session_identity(request):
    secret = os.environ.get("RENTAL_ACCOUNT_SERVICE_TOKEN", "")
    if not TOKEN_PATTERN.fullmatch(secret):
        return response({"error_code": "authentication_unavailable"}, 503)
    provided = request.headers.get("Authorization", "")
    if not provided.isascii() or not compare_digest(provided, "Bearer " + secret):
        return response({"error_code": "service_forbidden"}, 403)
    if not GoogleSheetsSetupMiddleware._is_configured():
        return response({"error_code": "authentication_unavailable"}, 503)
    user_id = request.session.get("user_id")
    try:
        session_version = parse_version(request.session.get("token_version"))
    except ValueError:
        return response({"error_code": "authentication_required"}, 401)
    if not isinstance(user_id, str) or not 1 <= len(user_id) <= 100:
        return response({"error_code": "authentication_required"}, 401)
    if request.session.get("owner_registration_required"):
        return response({"error_code": "authentication_required"}, 401)
    try:
        with request_sheet_cache():
            _, _, user = _find_user_record(user_id)
            if not user or parse_version(user["token_version"]) != session_version:
                return response({"error_code": "authentication_required"}, 401)
            identity = str(user["user_id"])
            username = user["username"]
            role = user["role"]
            active = _active_flag(user["is_active"])
            if (identity != user_id or not isinstance(username, str)
                    or not 1 <= len(username) <= 100
                    or role not in ("Customer", "Admin", "Owner")):
                return response({"error_code": "authentication_unavailable"}, 503)
            permissions = []
            if active and role == "Admin":
                grants = get_admin_permissions(user_id, user_id)
                permissions = [
                    key for key in RENTAL_PERMISSIONS
                    if grants.get(key) is True and (
                        key not in ADMIN_PERMISSION_PARENTS
                        or grants.get(ADMIN_PERMISSION_PARENTS[key]) is True
                    )
                ]
            return response({
                "external_user_id": identity,
                "username": username,
                "role": role,
                "is_active": active,
                "permissions": permissions,
            })
    except (GoogleAuthError, GSpreadException, RequestException, OSError,
            ValueError, TypeError, KeyError, PermissionError):
        return response({"error_code": "authentication_unavailable"}, 503)
