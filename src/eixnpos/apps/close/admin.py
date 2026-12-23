"""Admin for the close tables (docs/spec/README.md §7, close spec §1).

`Denomination` is the one table administered here: the PRD makes the set reference data
administered in Django admin in v1 (PRD §Non-goals, §Data), and swapping it must not need a code
change. Everything else is read-only:

- a `CloseRecord` and its lines are immutable evidence of money counted (PRD §5), so the admin
  cannot add, change or delete them — the model refuses it too;
- `BackupRun` rows are written by the backup command and finished in place; an admin form would
  be a way to fake "the backup worked";
- `CloseReportFile` is the accountant's file's outcome, written by the commit and by the retry
  command (spec §5.2) — read here to answer "why is there no file for S-000012", never edited;
- `CloseAuditEntry` and `BackupAuditEntry` use the shared read-only `AuditAdmin`, like every other
  audit trail.
"""

from typing import Any

from django.contrib import admin

from eixnpos.core.audit import AuditAdmin

from .models import (
    BackupAuditEntry,
    BackupDestination,
    BackupDestinationAuditEntry,
    BackupRun,
    CloseAuditEntry,
    CloseRecord,
    CloseRecordLine,
    CloseReportFile,
    Denomination,
)


@admin.register(Denomination)
class DenominationAdmin(admin.ModelAdmin):
    """The count sheet's rows, edited as reference data (PRD §Data, §18)."""

    list_display = ("display_order", "label", "value", "kind", "is_active", "version")
    list_filter = ("kind", "is_active")
    ordering = ("display_order", "pk")
    search_fields = ("label",)


class ReadOnlyAdmin(admin.ModelAdmin):
    """A table the admin may read and never write — every field read-only, no add or delete.

    `has_change_permission` is false so the change form is refused, not merely filled with
    read-only widgets; that is the same rule the model's `save()`/`delete()` overrides enforce
    underneath, so bypassing the admin does not bypass the rule (close spec §1).
    """

    def has_add_permission(self, request: Any) -> bool:
        return False

    def has_change_permission(self, request: Any, obj: Any = None) -> bool:
        return False

    def has_delete_permission(self, request: Any, obj: Any = None) -> bool:
        return False

    def get_readonly_fields(self, request: Any, obj: Any = None) -> list[str]:
        return [field.name for field in self.model._meta.fields]


@admin.register(CloseRecord)
class CloseRecordAdmin(ReadOnlyAdmin):
    """The immutable close record: readable, never editable or deletable (PRD §5)."""

    list_display = (
        "session",
        "closed_at",
        "closed_by",
        "counted_total",
        "expected_cash",
        "difference",
        "direction",
    )
    list_filter = ("direction",)
    date_hierarchy = "closed_at"
    ordering = ("-closed_at", "-pk")


@admin.register(CloseRecordLine)
class CloseRecordLineAdmin(ReadOnlyAdmin):
    """The record's denomination lines, read-only for the same reason as the record."""

    list_display = (
        "record",
        "kind",
        "label",
        "value",
        "counted_qty",
        "removed_qty",
        "kept_qty",
    )
    list_filter = ("kind",)


@admin.register(BackupRun)
class BackupRunAdmin(ReadOnlyAdmin):
    """Operational history the command writes; an admin edit would falsify a dump's outcome."""

    list_display = ("started_at", "status", "filename", "size_bytes", "triggered_by", "finished_at")
    list_filter = ("status", "trigger_source")
    date_hierarchy = "started_at"


@admin.register(CloseReportFile)
class CloseReportFileAdmin(ReadOnlyAdmin):
    """The accountant's file's outcome per record (spec §5.2): read to explain a missing file."""

    list_display = ("filename", "status", "at", "record")
    list_filter = ("status",)
    date_hierarchy = "at"


@admin.register(BackupDestination)
class BackupDestinationAdmin(ReadOnlyAdmin):
    """The stored export directory, written only by the service that tested the path (PRD §6.3).

    Read-only on purpose: an admin form would save a path nobody checked, which is the one thing
    the panel's "tested before it is saved" rule exists to prevent.
    """

    list_display = ("path", "updated_at", "updated_by")


admin.site.register(CloseAuditEntry, AuditAdmin)
admin.site.register(BackupAuditEntry, AuditAdmin)
admin.site.register(BackupDestinationAuditEntry, AuditAdmin)
