"""URL root. `/api/*` is the only API prefix (ADR 0014)."""

from django.contrib import admin
from django.db import Error, connection
from django.http import JsonResponse
from django.urls import include, path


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
]
