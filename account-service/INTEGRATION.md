# Account service integration — Phase 9

## 1. Architecture and scope

Imported from account branch `ee2ea24`, which had unrelated Git history. The account service is placed in `account-service/`; the original account application and Google Sheets users remain separate from rental SQLite.

Browser → Vite → FastAPI (rental APIs) → Django (private identity verification) → Google Sheets.
Browser → Vite → Django (account forms).
Django uses its own SQLite session store; FastAPI owns rental bookings, units, inspections, payments and local external identity mappings.

The root `compose.yaml` remains the two-service stack. Adding `compose.account.yaml` opts into the three-service local stack. No host port is published for Django.

## 2. Private identity contract

`GET /internal/auth/session/` (Django internal network only):

- Authorization: Bearer service token (32–128 URL-safe characters).
- Cookie: `rental_account_session` (Django server-side session key).
- 200: external_user_id, username, role, is_active, permissions.
- 401: authentication_required (missing, expired or revoked session in a configured service).
- 403: service_forbidden (wrong service credential; FastAPI treats this as unavailable).
- 503: authentication_unavailable (invalid service setup or unavailable Sheets).
- JSON identity responses are no-store. Do not expose internal routes through the browser proxy.

Django reads the current account and token_version and recalculates effective Admin permissions. A child grant requires the corresponding parent grant. Customer and Owner have empty explicit rental permission lists; FastAPI retains its role and permission policy. Inactive identities are rejected before rental operations. No password or email crosses the identity contract.

FastAPI `DjangoAuthProvider` verifies the session over HTTP with a 5-second timeout, no automatic retry or redirect following, and validates the response fields. Missing or invalid provider configuration retains `UnavailableAuthProvider`. Cookie-authenticated unsafe methods require exactly the configured browser Origin; invalid Origin returns 403 permission_denied. Browser-supplied identity headers and role claims are not trusted.

## 3. Browser routes

| Route | Handler |
| --- | --- |
| /api/v1/auth/me | FastAPI; current username, role and sorted effective permissions only |
| /account/login/?next=%2F | Django login; successful login returns to React |
| /account/profile/ | Django account profile |
| /account/rental-logout/ | GET confirmation; POST with Django CSRF protection |
| /account/setup/ | Token-protected setup for an authorized Sheets environment |

The session summary uses Cache-Control: no-store, including its handled authentication errors. 401 means login is required, 403 account_inactive means access is disabled, and 503 means verification is unavailable. With no account configuration the original protected API fallback is 503. A configured service can return 401 for missing cookies even while Sheets is unconfigured; public health and catalog APIs do not authenticate.

Frontend account controls are informational and support loading, authenticated, anonymous, inactive and unavailable states. Management links are not authorization evidence; the management overview remains a preview and the backend checks every protected operation. Private page data is remounted on session-summary changes.

Django sessions use a database-backed, HttpOnly, SameSite=Lax cookie with a 24-hour age; previous signed-cookie sessions require a new login. Logout deletes the server-side session. Django CSRF middleware protects forms. FastAPI does not issue separate browser tokens.

## 4. Opt-in local Docker configuration

Required environment variables (do not commit their values):

| Variable | Purpose |
| --- | --- |
| DJANGO_SECRET_KEY | Private Django signing secret |
| RENTAL_ACCOUNT_SERVICE_TOKEN | Random shared secret for Django and FastAPI |
| RENTAL_BROWSER_ORIGIN | Exact browser origin, no path or trailing slash |
| DJANGO_COOKIE_SECURE | Overlay defaults to 0 for loopback HTTP; use 1 with HTTPS |
| ORDERSYS_SETUP_TOKEN | Optional one-time setup token; provision only for authorized setup |

The overlay configures `DJANGO_SESSION_DB=/data/sessions.sqlite3`, allowed hosts, CSRF trusted origin, FastAPI's private identity URL and the opt-in Vite account proxy. Persistent project-specific volumes: sqlite_data (rental), account_sessions (session store), account_private (Sheets configuration and uploaded credentials). Django runs its own migrations on startup. Do not share these volumes between unrelated environments.

For a fresh, authorized local environment, set random secrets in the current PowerShell process (not a tracked file):

```powershell
$env:DJANGO_SECRET_KEY = [Guid]::NewGuid().ToString("N") + [Guid]::NewGuid().ToString("N")
$env:RENTAL_ACCOUNT_SERVICE_TOKEN = [Guid]::NewGuid().ToString("N") + [Guid]::NewGuid().ToString("N")
$env:RENTAL_BROWSER_ORIGIN = "http://127.0.0.1:5173"
$env:DJANGO_COOKIE_SECURE = "0"
docker compose -p rental-account-dev -f compose.yaml -f compose.account.yaml up --build -d --wait --wait-timeout 150
```

Run only when ports 5173 and 8000 are available. Do not stop other projects or delete volumes merely to resolve a port conflict. Reuse securely stored secrets for the same environment; the example generates new development-only values. Open the application at the exact configured browser origin. Without authorized Sheets configuration real accounts cannot authenticate. Do not use this example for public deployment.

## 5. Google Sheets handoff (pending real-data acceptance)

The expected worksheet names are `Users`, `AdminPermissions`, and `PasswordResetTokens`. Exact headers are defined in `google_sheets/setup_sheets.py`. Source credentials are managed only by the account service. Its private config may take precedence over environment-provided GOOGLE_APPLICATION_CREDENTIALS and GOOGLE_SHEETS_ID.

Before real connection, obtain an approved test spreadsheet and privately provision the Service Account JSON and appropriate access from the account owner. Verify the schema and permissions with the team. The existing setup page validates editor access and may initialize missing worksheets/headers, and can start first-Owner registration; do not use it on a shared live sheet without explicit approval and a recovery plan. Do not upload credentials to the repository or return them from API endpoints.

Real Sheets access, real account data compatibility, real password-reset delivery (currently console email), production HTTPS/secret rotation, and operational limits must be accepted separately. Revocation is checked on subsequent requests; it is not a guarantee of canceling an already-running transaction.

## 6. Verification record

Phase 9.7: 191 HTTP E2E assertions passed using real Django session/login forms, FastAPI, Vite proxy and simulated Sheets rows. Payment was confirmed through the existing internal rental service with a simulated payment, not a payment gateway.

Phase 9.8: the isolated regression runner completed successfully on 2026-12-06, including dependency checks, FastAPI contract/functional/security tests, API conventions, Ruff, Bandit (backend app), Django tests, frontend Node tests and Vite build, Gitleaks, authenticated E2E, Alembic current/check, SQLite integrity/foreign keys and isolated cleanup. The exact pre-documentation Git tree was verified before and after:

`7bd340ae2c3f3d2a6d04f723bb89c9db56967ae4`

The isolated project was removed without deleting the Dev or Demo volumes. No actual Google Sheets access, real credentials, externally published account service, or real payment gateway was used. The Phase 9.9 documentation update changes only Markdown files; it does not change the tested application or CI configuration.

Phase 10.7: risk integration now uses view_risks and manage_risks in the private session contract; child grants require their parent. Maintenance record creation also requires view_products_inventory and update_equipment. The isolated regression and 305 HTTP E2E checks passed with actual Django sessions and simulated Sheets, not real credentials or a production migration.

Remaining cross-module work: real Sheets acceptance, payment gateway integration, operational risk policy configuration and scheduling, statistics, and production deployment/acceptance. See [rental integration contract](../docs/rental/INTEGRATION.md).
