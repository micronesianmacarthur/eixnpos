"""The `/api` routes of the sales slice: the session bar, the till and its receipt (spec §6).

This module is included under `api/`, so the patterns carry no leading slash and match the spec's
table exactly (`/api/session`, `/api/session/current`, `/api/sales/search`, `/api/sales/complete`,
`/api/sales/{number}/…`). The literal segments are declared before the `<int:number>` siblings
even though the integer converter could not match them; keeping the table in the spec's order is
what makes it reviewable.

**No session-post route exists here, on purpose.** Posting a session is the close register's act
and the only path to it is `POST /api/close/{session}/commit` (PRD §1.3, ADR 0007). The absence is
asserted by `tests/test_sales_api.py`, so a future "POST /api/session/post" is a failing test
rather than a second door into the one-way transition.
"""

from django.urls import path

from . import views

urlpatterns = [
    # The trading session: the store's one batch, read by the bar and opened by any role (§1.2).
    path("session", views.SessionView.as_view(), name="sales-session"),
    path("session/current", views.SessionCurrentView.as_view(), name="sales-session-current"),
    # The till: search, completion, then the one document each sale has.
    path("sales/search", views.SaleSearchView.as_view(), name="sales-search"),
    path("sales/complete", views.SaleCompleteView.as_view(), name="sales-complete"),
    path("sales/<int:number>/receipt", views.SaleReceiptView.as_view(), name="sales-receipt"),
    # The two reversals: a void in the open session, a return against a posted one (§4, §5).
    path("sales/<int:number>/void", views.SaleVoidView.as_view(), name="sales-void"),
    path(
        "sales/<int:number>/return/preview",
        views.SaleReturnPreviewView.as_view(),
        name="sales-return-preview",
    ),
    path("sales/<int:number>/return", views.SaleReturnView.as_view(), name="sales-return"),
    # Sales Manager: the read-only ledger of sales and returns (§4-§5). GET only — there is no
    # write route on this surface, and the absence is asserted by the tests rather than assumed.
    path(
        "sales-manager/rows",
        views.SalesManagerRowsView.as_view(),
        name="sales-manager-rows",
    ),
    path(
        "sales-manager/sales/<int:number>",
        views.SalesManagerSaleView.as_view(),
        name="sales-manager-sale",
    ),
    path(
        "sales-manager/sales/<int:number>/receipt",
        views.SalesManagerReceiptView.as_view(),
        name="sales-manager-receipt",
    ),
    path(
        "sales-manager/sales/<int:number>/handoff",
        views.SalesManagerHandoffView.as_view(),
        name="sales-manager-handoff",
    ),
    path(
        "sales-manager/returns/<int:number>",
        views.SalesManagerReturnView.as_view(),
        name="sales-manager-return",
    ),
    path(
        "sales-manager/customers/<int:customer_id>/purchases",
        views.SalesManagerPurchasesView.as_view(),
        name="sales-manager-purchases",
    ),
]
