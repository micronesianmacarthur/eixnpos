"""The `/api/settings/…` routes: one tab per path (docs/spec/app-settings.md §5).

`/api/*` is the only API prefix (ADR 0014); this module is included under `api/settings/`, so
the patterns carry no leading slash. The paths are the spec's table verbatim, without a
trailing slash. Backups stay absent: README §2 gives `BackupRun` to the close app and no card
has added its routes yet. The denomination paths are here because this area edits that set, but
they relay `close.services` (spec §5).

`GET /localisation/options` is a read only. The §5 table's `GET/PATCH` row is a typo against
§4, which defines the reference data as served; a write path over a compiled fixture has no
meaning and no storage to write to.
"""

from django.urls import path

from . import views

urlpatterns = [
    path("business", views.BusinessView.as_view(), name="settings-business"),
    path("business/logo", views.LogoView.as_view(), name="settings-business-logo"),
    path("localisation", views.LocalisationView.as_view(), name="settings-localisation"),
    path(
        "localisation/options",
        views.LocalisationOptionsView.as_view(),
        name="settings-localisation-options",
    ),
    path(
        "tax/categories",
        views.TaxCategoryListView.as_view(),
        name="settings-tax-categories",
    ),
    path(
        "tax/categories/<int:pk>/rates",
        views.TaxRateView.as_view(),
        name="settings-tax-rates",
    ),
    path(
        "tax/categories/<int:pk>/archive",
        views.TaxArchiveView.as_view(),
        name="settings-tax-archive",
    ),
    path("defaults", views.DefaultsView.as_view(), name="settings-defaults"),
    path("interface", views.InterfaceView.as_view(), name="settings-interface"),
    path(
        "interface/reset",
        views.InterfaceResetView.as_view(),
        name="settings-interface-reset",
    ),
    path("security", views.SecurityView.as_view(), name="settings-security"),
    path("audit", views.AuditView.as_view(), name="settings-audit"),
    path("first-run", views.FirstRunView.as_view(), name="settings-first-run"),
    path(
        "first-run/skip",
        views.FirstRunSkipView.as_view(),
        name="settings-first-run-skip",
    ),
    # The denomination set is `close`'s data, read and edited here (spec §5).
    path(
        "denominations",
        views.DenominationListView.as_view(),
        name="settings-denominations",
    ),
    path(
        "denominations/<int:pk>/retire",
        views.DenominationRetireView.as_view(),
        name="settings-denomination-retire",
    ),
]
