"""The `/api/users/…` routes: the staff screens' data contract (users.md §4, PRD §5).

`/api/*` is the only API prefix (ADR 0014). This module is the staff slice; `auth_urls` is the
sign-in slice, kept separate so the two never share an edit. It is included under
`api/users/`, which is why the patterns here carry no leading slash; the list itself
(`/api/users`, no trailing slash) is declared in the project's URL root because the spec
writes it without one.

Every route is Manager/Admin (PRD §5.1); the view checks the caller's role first and the
service re-checks authority over the specific account, because the UI is an affordance and the
server is the control (PRD §2.2).
"""

from django.urls import path

from . import views

urlpatterns = [
    path("<int:pk>", views.StaffDetailView.as_view(), name="users-detail"),
    path("<int:pk>/role", views.RoleChangeView.as_view(), name="users-role"),
    path("<int:pk>/archive", views.ArchiveView.as_view(), name="users-archive"),
    path("<int:pk>/restore", views.RestoreView.as_view(), name="users-restore"),
    path("<int:pk>/reset-password", views.PasswordResetView.as_view(), name="users-reset-password"),
    path("<int:pk>/reset-pin", views.PinResetView.as_view(), name="users-reset-pin"),
    path("<int:pk>/audit", views.UserAuditView.as_view(), name="users-audit"),
]
