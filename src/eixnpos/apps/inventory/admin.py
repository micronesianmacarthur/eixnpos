"""Read-only admin for the inventory audit trail and the stock-adjustment documents (spec §1).

The audit trail is readable so an operator can investigate who changed a product master record;
the adjustment header and its lines are readable so a posted count can be inspected. None of the
three is writable: rows are written by the services only, and the models refuse an update even if
someone reaches past the admin. Registering them read-only is the second half of the §1
immutability rule — the model is the first.
"""

from typing import Any

from django.contrib import admin

from eixnpos.core.audit import AuditAdmin

from .models import (
    CategoryAuditEntry,
    InventoryAuditEntry,
    StockAdjustment,
    StockAdjustmentLine,
)


class PostedDocumentAdmin(admin.ModelAdmin):
    """A posted document is evidence: the admin may read it and may not change it.

    Adding, changing and deleting are all refused, and every field is marked read-only, so a
    superuser who can reach the detail page still cannot edit a value. The lines are reachable
    as their own read-only registration rather than an inline, because an inline would offer its
    own add form on an open sheet — which is the service's job, not the admin's.
    """

    def has_add_permission(self, request: Any) -> bool:
        return False

    def has_change_permission(self, request: Any, obj: Any = None) -> bool:
        return False

    def has_delete_permission(self, request: Any, obj: Any = None) -> bool:
        return False

    def get_readonly_fields(self, request: Any, obj: Any = None) -> list[str]:
        return [field.name for field in self.model._meta.fields]


class StockAdjustmentAdmin(PostedDocumentAdmin):
    """The count documents, newest first (spec §8 list)."""

    list_display = ("number", "state", "started_at", "started_by", "posted_at")
    list_filter = ("state",)
    date_hierarchy = "started_at"
    ordering = ("-started_at", "-pk")


class StockAdjustmentLineAdmin(PostedDocumentAdmin):
    """The count lines; the sheet and the posted document read the same rows (§1)."""

    list_display = ("adjustment", "product", "state", "counted_qty", "cause_code")
    list_filter = ("state", "cause_code")
    ordering = ("-pk",)


admin.site.register(InventoryAuditEntry, AuditAdmin)
admin.site.register(CategoryAuditEntry, AuditAdmin)
admin.site.register(StockAdjustment, StockAdjustmentAdmin)
admin.site.register(StockAdjustmentLine, StockAdjustmentLineAdmin)
