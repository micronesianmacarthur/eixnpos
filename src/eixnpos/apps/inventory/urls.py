"""The `/api/…` routes of the inventory slice (spec §7, PRD §1-§5, §13).

This module is included under `api/`, so the patterns carry no leading slash and the collection
paths match the spec's table exactly (`/api/products`, `/api/receivings`, `/api/repacks`,
`/api/adjustments`). The sub-resources are declared before their `<int:pk>` sibling even though
the integer converter could not match them; keeping the table in the spec's order is what makes
it reviewable.

`POST /api/contributions/{id}/settle` ships here now that `customers` exists: it calls
`customers.services.apply_settlement_credit`, takes the inventory row lock first (README §2.1
rule 6) and is declared below with the rest of the owner-panel surface (inventory.md §7).
"""

from django.urls import path

from . import views

urlpatterns = [
    # Products: the catalogue, its search, low-stock list, prefill hint and stock actions.
    path("products", views.ProductListView.as_view(), name="inventory-products"),
    path("products/search", views.ProductSearchView.as_view(), name="inventory-products-search"),
    path(
        "products/low-stock",
        views.ProductLowStockView.as_view(),
        name="inventory-products-low-stock",
    ),
    path(
        "products/retail-prefill",
        views.ProductRetailPrefillView.as_view(),
        name="inventory-products-retail-prefill",
    ),
    path("products/<int:pk>", views.ProductDetailView.as_view(), name="inventory-product-detail"),
    path(
        "products/<int:pk>/archive",
        views.ProductArchiveView.as_view(),
        name="inventory-product-archive",
    ),
    path(
        "products/<int:pk>/restore",
        views.ProductRestoreView.as_view(),
        name="inventory-product-restore",
    ),
    path(
        "products/<int:pk>/opening-stock",
        views.ProductOpeningStockView.as_view(),
        name="inventory-product-opening-stock",
    ),
    path(
        "products/<int:pk>/movements",
        views.ProductMovementsView.as_view(),
        name="inventory-product-movements",
    ),
    # Opening stock's CSV screen: the one import route (dry run and commit) and the template
    # download the screen links to (PRD §5, spec §7). Neither is a second parser.
    path(
        "opening-stock/import",
        views.OpeningStockImportView.as_view(),
        name="inventory-opening-stock-import",
    ),
    path(
        "opening-stock/template",
        views.OpeningStockTemplateView.as_view(),
        name="inventory-opening-stock-template",
    ),
    # Categories: archive only, no restore route (spec §7). `lookup` sits beside the `<int:pk>`
    # detail route in the spec's order; declared first so the table reads as the spec writes it.
    path("categories", views.CategoryListView.as_view(), name="inventory-categories"),
    path(
        "categories/lookup",
        views.CategoryLookupView.as_view(),
        name="inventory-category-lookup",
    ),
    path(
        "categories/<int:pk>",
        views.CategoryDetailView.as_view(),
        name="inventory-category-detail",
    ),
    path(
        "categories/<int:pk>/archive",
        views.CategoryArchiveView.as_view(),
        name="inventory-category-archive",
    ),
    # Receiving: the receive screen's history and its immutable detail.
    path("receivings", views.ReceivingListView.as_view(), name="inventory-receivings"),
    path(
        "receivings/<int:pk>",
        views.ReceivingDetailView.as_view(),
        name="inventory-receiving-detail",
    ),
    # Repack: the history report and the mapping, preview and execution routes.
    path("repacks", views.RepackHistoryView.as_view(), name="inventory-repacks"),
    path(
        "repacks/mappings",
        views.RepackMappingListView.as_view(),
        name="inventory-repack-mappings",
    ),
    path("repacks/preview", views.RepackPreviewView.as_view(), name="inventory-repack-preview"),
    path("repacks/execute", views.RepackExecuteView.as_view(), name="inventory-repack-execute"),
    # The owner contribution settlement (inventory.md §7): the two-way edge's write half.
    path(
        "contributions/<int:pk>/settle",
        views.ContributionSettleView.as_view(),
        name="inventory-contribution-settle",
    ),
    # The §13 FIFO valuation report.
    path("inventory/valuation", views.InventoryValuationView.as_view(), name="inventory-valuation"),
    # Stock adjustments: the list/start, the variance report, then one sheet and its actions.
    path("adjustments", views.AdjustmentListView.as_view(), name="inventory-adjustments"),
    path(
        "adjustments/report",
        views.AdjustmentReportView.as_view(),
        name="inventory-adjustments-report",
    ),
    path(
        "adjustments/<int:pk>",
        views.AdjustmentDetailView.as_view(),
        name="inventory-adjustment-detail",
    ),
    path(
        "adjustments/<int:pk>/lines",
        views.AdjustmentLineCountView.as_view(),
        name="inventory-adjustment-lines",
    ),
    path(
        "adjustments/<int:pk>/lines/<int:line_id>/reset",
        views.AdjustmentLineResetView.as_view(),
        name="inventory-adjustment-line-reset",
    ),
    path(
        "adjustments/<int:pk>/preview",
        views.AdjustmentPreviewView.as_view(),
        name="inventory-adjustment-preview",
    ),
    path(
        "adjustments/<int:pk>/post",
        views.AdjustmentPostView.as_view(),
        name="inventory-adjustment-post",
    ),
    path(
        "adjustments/<int:pk>/cancel",
        views.AdjustmentCancelView.as_view(),
        name="inventory-adjustment-cancel",
    ),
]
