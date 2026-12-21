"""URL root. `/api/*` is the only API prefix (ADR 0014)."""

from django.contrib import admin
from django.db import Error, connection
from django.db.migrations.executor import MigrationExecutor
from django.http import JsonResponse
from django.urls import include, path, re_path

from eixnpos import spa
from eixnpos.apps.app_settings.views import ShopView, logo_file
from eixnpos.apps.customers.views import CustomerListView
from eixnpos.apps.suppliers.views import SupplierListView
from eixnpos.apps.users.views import StaffListView


def schema_ready() -> bool:
    """Whether every migration this code knows about is applied (docs/ops/deployment.md §8).

    An empty plan for the code's leaf nodes means nothing is left to apply. Reading the plan fails
    where the schema has never been created at all — a virgin database has no `django_migrations`
    table — and that is a pending schema, not a broken health check: `schema = False`, not a 500.
    """
    try:
        executor = MigrationExecutor(connection)
        return not executor.migration_plan(executor.loader.graph.leaf_nodes())
    except Error:
        return False


def healthz(request):
    """Compose's healthcheck and the owner's smoke test (docs/ops/deployment.md §8).

    Two questions, because they fail differently: `db` is whether the database answers, and
    `schema` whether its migrations are applied. A connection alone is not a working till — a
    database that was never migrated answers the probe and refuses every API call — so that
    install reads `503` here.

    While a restore holds the shop in maintenance mode this answers `200` with `status:
    "maintenance"` instead of a `503` on the database probe: the load is a deliberate, supervised
    state, not a failure, and a container that reports itself unhealthy mid-load is one a
    supervisor might restart — over a database that is half-replaced. The `db` flag still tells the
    truth, so the smoke test can see the difference. No `schema` key is reported there: the
    database is exactly what is being replaced.
    """
    from eixnpos.apps.close import maintenance

    try:
        connection.ensure_connection()
        db = True
    except Error:
        db = False
    if maintenance.is_on():
        return JsonResponse({"status": "maintenance", "db": db})
    if not db:
        return JsonResponse({"status": "error", "db": False, "schema": False}, status=503)
    if not schema_ready():
        return JsonResponse({"status": "error", "db": True, "schema": False}, status=503)
    return JsonResponse({"status": "ok", "db": True, "schema": True})


urlpatterns = [
    path("healthz", healthz, name="healthz"),
    path("admin/", admin.site.urls),
    path("api/auth/", include("eixnpos.apps.users.auth_urls")),
    # The staff list is written without a trailing slash and the rest of the slice lives under
    # `api/users/`, exactly as users.md §4's table spells the paths.
    path("api/users", StaffListView.as_view(), name="users-list"),
    path("api/users/", include("eixnpos.apps.users.urls")),
    # The supplier list is written without a trailing slash; the rest of the slice lives under
    # `api/suppliers/`, exactly as suppliers.md §6 spells the paths.
    path("api/suppliers", SupplierListView.as_view(), name="suppliers-list"),
    path("api/suppliers/", include("eixnpos.apps.suppliers.urls")),
    # The customer list is written without a trailing slash; the rest of the slice lives under
    # `api/customers/`, exactly as customers.md §4 spells the paths.
    path("api/customers", CustomerListView.as_view(), name="customers-list"),
    path("api/customers/", include("eixnpos.apps.customers.urls")),
    # Inventory's whole `/api` surface, written without a leading slash in its own module exactly
    # as inventory.md §7 spells it (`/api/products`, `/api/receivings`, `/api/repacks`, …).
    path("api/", include("eixnpos.apps.inventory.urls")),
    # The till's surface, written the same way: `/api/session`, `/api/sales/complete`, … exactly
    # as sales.md §6 spells them. No session-post route exists there — that is Close's (ADR 0007).
    path("api/", include("eixnpos.apps.sales.urls")),
    # The close register's surface: `/api/close/…` and `/api/backups/…`, exactly as close.md
    # §3-§6 spells them. It is the only path that posts a session (ADR 0007).
    path("api/", include("eixnpos.apps.close.urls")),
    # The dashboard's one read: `/api/dashboard`, every card in one payload (dashboard.md §1).
    path("api/", include("eixnpos.apps.dashboard.urls")),
    # The public shell read: the sign-in card and the till before any settings area exists
    # (ADR 0032). It returns four non-management values and is the one open `/api` read.
    path("api/shop", ShopView.as_view(), name="shop"),
    path("api/settings/", include("eixnpos.apps.app_settings.urls")),
    # The business logo is public identity: the sign-in card and the receipts render it before
    # there is a session. Only the names the service writes are reachable (app_settings.views).
    path("media/logos/<str:filename>", logo_file, name="business-logo-file"),
    # Order matters below (ADR 0014 §5). An unknown `/api/…` path answers the API's own JSON 404,
    # and only then does everything else fall through to the SPA shell, so a deep client route
    # survives a refresh while a mistyped endpoint can never be answered with HTML.
    re_path(r"^api/.*$", spa.api_not_found, name="api-not-found"),
    re_path(r"^(?!api/|admin/|static/|media/|healthz).*$", spa.spa_index, name="spa-index"),
]
