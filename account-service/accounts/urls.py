
from django.urls import path
from accounts import views

urlpatterns = [
    path("setup/", views.google_sheets_setup_view, name="google_sheets_setup"),
    path("site-settings/", views.site_settings_view, name="site_settings"),
    path("", views.home_view, name="home"),
    path("register/", views.register_view, name="register"),
    path("login/", views.login_view, name="login"),
    path("logout/", views.logout_view, name="logout"),
    path("rental-logout/", views.rental_logout_view, name="rental_logout"),
    path("profile/", views.profile_view, name="profile"),
    path("products/", views.products_view, name="products"),
    path("cart/", views.cart_view, name="cart"),

    # 管理後台
    path(
        "admin-dashboard/",
        views.admin_dashboard,
        name="admin_dashboard"
    ),

    # 系統管理後台
    path(
        "owner-dashboard/",
        views.owner_dashboard,
        name="owner_dashboard"
    ),
    path("features/<str:feature>/", views.feature_page_view, name="feature_page"),

    path(
        "user-management/",
        views.user_management_view,
        name="user_management"
    ),
    path(
        "user-management/<str:user_id>/permissions/",
        views.admin_permissions_view,
        name="admin_permissions"
    ),

    path(
        "user-management/<str:user_id>/toggle-active/",
        views.toggle_user_active_view,
        name="toggle_user_active"
    ),

    path(
        "user-management/<str:user_id>/change-role/",
        views.change_user_role_view,
        name="change_user_role"
    ),

    path(
        "user-management/<str:user_id>/force-logout/",
        views.force_logout_view,
        name="force_logout"
    ),

    path(
        "change-password/",
        views.change_password_view,
        name="change_password"
    ),

    path(
        "forgot-password/",
        views.forgot_password_view,
        name="forgot_password"
    ),

    path(
        "reset-password/<str:token>/",
        views.reset_password_view,
        name="reset_password"
    ),
]
