"""URL root. `/api/*` is the only API prefix (ADR 0014)."""

from django.contrib import admin
from django.db import Error, connection
from django.http import JsonResponse
from django.urls import include, path

from eixnpos.apps.users.views import StaffListView


def healthz(request):
    """Compose's healthcheck and the owner's smoke test (docs/ops/deployment.md §8)."""
    try:
        connection.ensure_connection()
    except Error:
        return JsonResponse({"status": "error", "db": False}, status=503)
    return JsonResponse({"status": "ok", "db": True})


urlpatterns = [
    path("healthz", healthz, name="healthz"),
    path("admin/", admin.site.urls),
    path("api/auth/", include("eixnpos.apps.users.auth_urls")),
    # The staff list is written without a trailing slash and the rest of the slice lives under
    # `api/users/`, exactly as users.md §4's table spells the paths.
    path("api/users", StaffListView.as_view(), name="users-list"),
    path("api/users/", include("eixnpos.apps.users.urls")),
]
