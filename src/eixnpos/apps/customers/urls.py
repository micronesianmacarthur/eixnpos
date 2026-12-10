"""The `/api/customers/…` routes: the customers screens' data contract (spec §4, PRD §5-§7).

`/api/*` is the only API prefix (ADR 0014). This module is included under `api/customers/`, so
the patterns carry no leading slash; the list itself (`/api/customers`, no trailing slash) is
declared in the project's URL root because the spec writes it without one, exactly as the
suppliers slice does.

`GET /api/customers/{id}/purchases` is **not** declared here: a purchase history is a read of the
sales tables, so it is served on the sales manager's surface at
`/api/sales-manager/customers/{id}/purchases` (spec §4). Exposing it here would add an undeclared
customers → sales edge beside the declared sales → customers one (spec/README §2.1 rule 6).
`search` is declared before the `<int:pk>` detail route so the table reads in the spec's order.
"""

from django.urls import path

from . import views

urlpatterns = [
    path("search", views.CustomerSearchView.as_view(), name="customers-search"),
    path("<int:pk>", views.CustomerDetailView.as_view(), name="customers-detail"),
    path("<int:pk>/archive", views.CustomerArchiveView.as_view(), name="customers-archive"),
    path("<int:pk>/restore", views.CustomerRestoreView.as_view(), name="customers-restore"),
    path("<int:pk>/owner", views.CustomerOwnerView.as_view(), name="customers-owner"),
    path("<int:pk>/payments", views.CustomerPaymentsView.as_view(), name="customers-payments"),
    path("<int:pk>/activity", views.CustomerActivityView.as_view(), name="customers-activity"),
    path("<int:pk>/audit", views.CustomerAuditView.as_view(), name="customers-audit"),
]
