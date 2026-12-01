from django.shortcuts import redirect

from google_sheets.client import _get_credentials_path, _get_spreadsheet_id


class GoogleSheetsSetupMiddleware:
    """Keep the app unavailable until its private Sheets connection is configured."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if not self._is_configured():
            if request.session.get("user_id"):
                request.session.flush()
            if request.path != "/setup/":
                return redirect("google_sheets_setup")
        elif (
            request.session.get("owner_registration_required")
            and request.path != "/register/"
        ):
            return redirect("register")
        return self.get_response(request)

    @staticmethod
    def _is_configured():
        try:
            _get_credentials_path()
            _get_spreadsheet_id()
            return True
        except (EnvironmentError, OSError, AttributeError):
            return False
