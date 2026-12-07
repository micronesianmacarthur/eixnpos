"""The `/api/auth/` routes (users.md §4).

`/api/*` is the only API prefix (ADR 0014) and this is the authentication slice of it; the
staff-account routes are a separate module, so two cards never edit one URL list.
"""

from django.urls import path

from . import views

urlpatterns = [
    path("login", views.LoginView.as_view(), name="users-login"),
    path("logout", views.LogoutView.as_view(), name="users-logout"),
    path("me", views.MeView.as_view(), name="users-me"),
    path("password", views.PasswordChangeView.as_view(), name="users-password"),
    path("pin", views.PinChangeView.as_view(), name="users-pin"),
]
