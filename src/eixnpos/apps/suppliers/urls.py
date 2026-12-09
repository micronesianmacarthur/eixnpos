"""The `/api/suppliers/…` routes: the suppliers screens' data contract (spec §6, PRD §4).

`/api/*` is the only API prefix (ADR 0014). This module is included under `api/suppliers/`, so
the patterns carry no leading slash; the list itself (`/api/suppliers`, no trailing slash) is
declared in the project's URL root because the spec writes it without one, exactly as the users
slice does.

`lookup`, `quick` and `options` are declared before the `<int:pk>` detail route even though the
integer converter could not match them; ordering them first keeps the table readable in the
same order as the spec's API table.
"""

from django.urls import path

from . import views

urlpatterns = [
    path("lookup", views.SupplierLookupView.as_view(), name="suppliers-lookup"),
    path("quick", views.SupplierQuickCreateView.as_view(), name="suppliers-quick"),
    path("options", views.SupplierOptionsView.as_view(), name="suppliers-options"),
    path("<int:pk>", views.SupplierDetailView.as_view(), name="suppliers-detail"),
    path("<int:pk>/archive", views.SupplierArchiveView.as_view(), name="suppliers-archive"),
    path("<int:pk>/restore", views.SupplierRestoreView.as_view(), name="suppliers-restore"),
    path("<int:pk>/audit", views.SupplierAuditView.as_view(), name="suppliers-audit"),
]
