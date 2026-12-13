from django.http import JsonResponse
from django.urls import include, path
from django.views.decorators.http import require_GET

from accounts.internal_auth import session_identity


@require_GET
def health(request):
    return JsonResponse({"status": "ok"})


urlpatterns = [
    path("account/", include("accounts.urls")),
    path("internal/auth/session/", session_identity, name="internal_session_identity"),
    path("internal/health/", health),
]
