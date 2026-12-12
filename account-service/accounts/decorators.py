from functools import wraps
from django.shortcuts import redirect
from django.http import HttpResponse, HttpResponseForbidden
from django.urls import reverse
from accounts.services import get_user_by_id
from google_sheets.client import request_sheet_cache
from gspread.exceptions import APIError
from urllib.parse import urlencode


def login_required(view_func):
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        try:
            with request_sheet_cache():
                return _authenticated_view(view_func, request, *args, **kwargs)
        except APIError:
            response = HttpResponse(
                "Google Sheets 暫時忙碌，請稍後再試。",
                status=503,
                content_type="text/plain; charset=utf-8",
            )
            response["Retry-After"] = "60"
            return response

    return wrapper


def _authenticated_view(view_func, request, *args, **kwargs):

    # 取得 Session 中的使用者 ID
    user_id = request.session.get("user_id")

    if not user_id:
        login_url = reverse("login")
        query = urlencode({"next": request.get_full_path()})
        return redirect(f"{login_url}?{query}")

    # 從 Google Sheets 重新取得使用者資料
    user = get_user_by_id(user_id)

    if not user:
        request.session.flush()
        login_url = reverse("login")
        query = urlencode({"next": request.get_full_path()})
        return redirect(f"{login_url}?{query}")

    # 比對登入版本
    session_version = request.session.get("token_version")
    current_version = user["token_version"]

    if session_version is None or int(session_version) != current_version:
        request.session.flush()
        login_url = reverse("login")
        query = urlencode({"next": request.get_full_path()})
        return redirect(f"{login_url}?{query}")

    # 更新 Session 中的使用者資訊
    request.session["username"] = user["username"]
    request.session["role"] = user["role"]

    # 將使用者資料提供給 View
    request.current_user = user

    return view_func(request, *args, **kwargs)


def role_required(*allowed_roles):
    def decorator(view_func):

        @wraps(view_func)
        @login_required
        def wrapper(request, *args, **kwargs):

            user = request.current_user

            if user["role"] not in allowed_roles:
                return HttpResponseForbidden(
                    "403 Forbidden：你沒有權限執行此操作。"
                )

            return view_func(request, *args, **kwargs)

        wrapper.allowed_roles = allowed_roles
        return wrapper

    return decorator
