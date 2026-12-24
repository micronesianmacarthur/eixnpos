"""The `/api` routes of the close register: the three steps, the report and backups (spec §3-§6).

This module is included under `api/`, so the patterns carry no leading slash and match the spec's
table exactly (`/api/close`, `/api/close/{session}/attempt`, `/api/close/{session}/commit`,
`/api/close/{session}/report.pdf`, `/api/backups`, …). The literal segments are declared before
their `<int:session>` sibling even though the integer converter could not match them; keeping the
table in the spec's order is what makes it reviewable, the same way `sales.urls` does.

`{session}` is the trading session's **id** — the `id` the session bar and this register's reads
return. The public reference (`S-000012`) is what the PDF is named after, but it is a rendered
number, not a key: looking a session up by it would mean reading a sales table this app does not
own (README §2.1 rule 2).

**Nothing here posts a session except `/commit`**, which is ADR 0007's only door. There is no
"post" alias, and `GET /api/close/{session}` tells a posted session's client `can_close: false`
instead of offering one (PRD acceptance 2).
"""

from django.urls import path

from . import views

urlpatterns = [
    # The register's entry state, the opening-float prefill and the close history (§1, §3).
    path("close", views.CloseRegisterView.as_view(), name="close-register"),
    path(
        "close/suggested-float",
        views.CloseSuggestedFloatView.as_view(),
        name="close-suggested-float",
    ),
    path("close/history", views.CloseHistoryView.as_view(), name="close-history"),
    # One session: its detail, then the attempt's three steps and the one commit (§3, §4).
    path("close/<int:session>", views.CloseSessionView.as_view(), name="close-session"),
    path("close/<int:session>/attempt", views.CloseAttemptView.as_view(), name="close-attempt"),
    path(
        "close/<int:session>/attempt/recount",
        views.CloseRecountView.as_view(),
        name="close-recount",
    ),
    path(
        "close/<int:session>/attempt/discard",
        views.CloseDiscardView.as_view(),
        name="close-discard",
    ),
    path(
        "close/<int:session>/attempt/summary",
        views.CloseSummaryView.as_view(),
        name="close-summary",
    ),
    path("close/<int:session>/commit", views.CloseCommitView.as_view(), name="close-commit"),
    # The report is rendered from the close record alone and never stored (§5). The accountant's
    # JSON is written at commit; `report-file` asks for the same write again (§5.2).
    path("close/<int:session>/report.pdf", views.CloseReportView.as_view(), name="close-report"),
    path(
        "close/<int:session>/report-file",
        views.CloseReportFileView.as_view(),
        name="close-report-file",
    ),
    # Backups: one run at a time, a verified export and an authority-checked download (§6).
    path("backups", views.BackupCollectionView.as_view(), name="backups"),
    # The export directory in force: managers/admins read it, an admin tests and saves it (§6).
    path(
        "backups/destination",
        views.BackupDestinationView.as_view(),
        name="backup-destination",
    ),
    # The restore (app-settings §6.6, ADR 0033): the dumps on disk, the run, and the poll that
    # answers from inside maintenance mode. The status route is last of the three literal paths
    # because the listing has shorter prefixes, and all three are declared before `<int:run>`.
    path("backups/files", views.BackupFilesView.as_view(), name="backup-files"),
    path("backups/restore", views.BackupRestoreView.as_view(), name="backup-restore"),
    path(
        "backups/restore/status",
        views.BackupRestoreStatusView.as_view(),
        name="backup-restore-status",
    ),
    path("backups/<int:run>/export", views.BackupExportView.as_view(), name="backup-export"),
    path("backups/<int:run>/download", views.BackupDownloadView.as_view(), name="backup-download"),
]
