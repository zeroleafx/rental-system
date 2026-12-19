import os
from importlib import import_module
from unittest.mock import patch

from django.conf import settings
from django.test import Client, TestCase, override_settings

TOKEN = "a" * 48
URL = "/internal/auth/session/"
USER = {
    "user_id": "external-1", "username": "demo", "role": "Admin",
    "is_active": "true", "token_version": 7,
}


@override_settings(ALLOWED_HOSTS=["testserver"], SESSION_COOKIE_SECURE=False)
class SessionIdentityTests(TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {"RENTAL_ACCOUNT_SERVICE_TOKEN": TOKEN})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.configured = patch("accounts.middleware.GoogleSheetsSetupMiddleware._is_configured", return_value=True)
        self.configured.start()
        self.addCleanup(self.configured.stop)
        self.client = Client()
        store = import_module(settings.SESSION_ENGINE).SessionStore()
        store["user_id"] = USER["user_id"]
        store["token_version"] = 7
        store["role"] = "Owner"  # Old session role is not trusted.
        store.save()
        self.session_key = store.session_key
        self.client.cookies[settings.SESSION_COOKIE_NAME] = self.session_key

    def get_identity(self):
        return self.client.get(URL, HTTP_AUTHORIZATION="Bearer " + TOKEN)

    def test_service_token_required(self):
        self.assertEqual(self.client.get(URL).status_code, 403)
        self.assertEqual(self.client.get(URL, HTTP_AUTHORIZATION="Bearer wrong").status_code, 403)

    def test_service_unconfigured(self):
        with patch.dict(os.environ, {"RENTAL_ACCOUNT_SERVICE_TOKEN": ""}):
            self.assertEqual(self.get_identity().status_code, 503)
        with patch("accounts.middleware.GoogleSheetsSetupMiddleware._is_configured", return_value=False):
            self.assertEqual(self.get_identity().status_code, 503)

    def test_admin_effective_permissions(self):
        with patch("accounts.internal_auth._find_user_record", return_value=(None, 2, USER)):
            with patch("accounts.internal_auth.get_admin_permissions", return_value={
                "view_rentals": True, "checkout_rentals": True,
                "return_rentals": False, "manage_equipment": True,
                "view_products_inventory": False, "view_users": True,
            }):
                result = self.get_identity()
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result["Cache-Control"], "no-store")
        self.assertEqual(result.json(), {
            "external_user_id": "external-1", "username": "demo",
            "role": "Admin", "is_active": True,
            "permissions": ["view_rentals", "checkout_rentals"],
        })

    def test_cancel_permission_requires_view_rentals(self):
        with patch("accounts.internal_auth._find_user_record", return_value=(None, 2, USER)):
            for grants, expected in (
                ({"cancel_rentals": True}, []),
                ({"view_rentals": True, "cancel_rentals": True}, ["view_rentals", "cancel_rentals"]),
            ):
                with patch("accounts.internal_auth.get_admin_permissions", return_value=grants):
                    result = self.get_identity()
                    self.assertEqual(result.status_code, 200)
                    self.assertEqual(result.json()["permissions"], expected)

    def test_risk_permissions_require_parent(self):
        with patch("accounts.internal_auth._find_user_record", return_value=(None, 2, USER)):
            for grants, expected in (
                ({"manage_risks": True}, []),
                ({"view_risks": True}, ["view_risks"]),
                ({"view_risks": True, "manage_risks": True}, ["view_risks", "manage_risks"]),
            ):
                with patch("accounts.internal_auth.get_admin_permissions", return_value=grants):
                    result = self.get_identity()
                    self.assertEqual(result.status_code, 200)
                    self.assertEqual(result.json()["permissions"], expected)

    def test_customer_and_owner_do_not_read_admin_grants(self):
        for role in ("Customer", "Owner"):
            with patch("accounts.internal_auth._find_user_record", return_value=(None, 2, {**USER, "role": role})):
                with patch("accounts.internal_auth.get_admin_permissions") as grants:
                    result = self.get_identity()
                    self.assertEqual(result.status_code, 200)
                    self.assertEqual(result.json()["role"], role)
                    self.assertEqual(result.json()["permissions"], [])
                    grants.assert_not_called()

    def test_missing_or_stale_account(self):
        for user in (None, {**USER, "token_version": 8}):
            with patch("accounts.internal_auth._find_user_record", return_value=(None, 2, user)):
                self.assertEqual(self.get_identity().status_code, 401)

    def test_inactive_account(self):
        with patch("accounts.internal_auth._find_user_record", return_value=(None, 2, {**USER, "is_active": "false"})):
            result = self.get_identity()
        self.assertEqual(result.status_code, 200)
        self.assertIs(result.json()["is_active"], False)

    def test_source_failure(self):
        with patch("accounts.internal_auth._find_user_record", side_effect=OSError("test failure")):
            self.assertEqual(self.get_identity().status_code, 503)

    def test_no_session(self):
        self.client.cookies.clear()
        self.assertEqual(self.get_identity().status_code, 401)

    def test_logout_invalidates_replayed_cookie(self):
        self.assertEqual(self.client.post("/account/logout/").status_code, 302)
        self.client.cookies[settings.SESSION_COOKIE_NAME] = self.session_key
        self.assertEqual(self.get_identity().status_code, 401)

    def test_logout_requires_csrf(self):
        client = Client(enforce_csrf_checks=True)
        client.cookies[settings.SESSION_COOKIE_NAME] = self.session_key
        self.assertEqual(client.post("/account/logout/").status_code, 403)


@override_settings(ALLOWED_HOSTS=["testserver"], SESSION_COOKIE_SECURE=False)
class RentalBrowserFlowTests(TestCase):
    def test_health_and_internal_path_not_redirected_by_setup(self):
        with patch("accounts.middleware.GoogleSheetsSetupMiddleware._is_configured", return_value=False):
            client = Client()
            self.assertEqual(client.get("/internal/health/").json(), {"status": "ok"})
            self.assertRedirects(client.get("/account/login/?next=%2F"), "/account/setup/", fetch_redirect_response=False)
            self.assertEqual(client.get("/account/setup/").status_code, 200)

    def test_login_next_returns_to_react(self):
        with patch("accounts.middleware.GoogleSheetsSetupMiddleware._is_configured", return_value=True):
            with patch("accounts.views.authenticate_user", return_value=USER):
                client = Client()
                result = client.post("/account/login/?next=%2F", {
                    "email": "example@example.test", "password": "example", "next": "/",
                })
        self.assertRedirects(result, "/", fetch_redirect_response=False)
        self.assertEqual(client.session["user_id"], USER["user_id"])

    def test_external_next_rejected(self):
        with patch("accounts.middleware.GoogleSheetsSetupMiddleware._is_configured", return_value=True):
            with patch("accounts.views.authenticate_user", return_value=USER):
                client = Client()
                result = client.post("/account/login/", {
                    "email": "example@example.test", "password": "example", "next": "https://other.example/",
                })
        self.assertRedirects(result, "/account/admin-dashboard/", fetch_redirect_response=False)

    def test_logout_requires_post_and_csrf_even_without_sheets(self):
        client = Client(enforce_csrf_checks=True)
        session = client.session
        session["user_id"] = USER["user_id"]
        session["token_version"] = 7
        session.save()
        old_key = session.session_key
        with patch("accounts.middleware.GoogleSheetsSetupMiddleware._is_configured", return_value=False):
            result = client.get("/account/rental-logout/")
            self.assertEqual(result.status_code, 200)
            self.assertEqual(client.session["user_id"], USER["user_id"])
            self.assertEqual(client.post("/account/rental-logout/").status_code, 403)
            csrf = client.cookies[settings.CSRF_COOKIE_NAME].value
            result = client.post("/account/rental-logout/", {"csrfmiddlewaretoken": csrf})
        self.assertRedirects(result, "/", fetch_redirect_response=False)
        store = import_module(settings.SESSION_ENGINE).SessionStore(session_key=old_key)
        self.assertIsNone(store.get("user_id"))


class DefaultAdminPermissionTests(TestCase):
    """Admins may answer support chats until an Owner explicitly revokes it."""

    def check(self, rows):
        from accounts import services
        with patch("accounts.services._find_user_record", return_value=(None, 2, USER)), \
                patch("accounts.services.get_worksheet"), \
                patch("accounts.services.get_records", return_value=rows):
            grants = services.get_admin_permissions(USER["user_id"], USER["user_id"])
            try:
                allowed = services.require_admin_permission(USER["user_id"], "handle_support")
            except PermissionError:
                allowed = False
        self.assertEqual(grants["handle_support"], allowed)
        return grants

    def test_granted_without_a_stored_row(self):
        grants = self.check([])
        self.assertEqual([key for key, value in grants.items() if value], ["handle_support"])

    def test_owner_can_revoke(self):
        row = {"admin_user_id": USER["user_id"], "permission_key": "handle_support", "is_granted": "FALSE"}
        self.assertFalse(self.check([row])["handle_support"])
        # Another admin's revocation does not matter.
        self.assertTrue(self.check([{**row, "admin_user_id": "other"}])["handle_support"])
