"""Read-only admin for the supplier audit trail (docs/spec/README.md §7, spec §1).

The trail is readable so an operator can investigate who did what; it is never writable. Rows are
written by the services only, and the model refuses an update or delete even if someone reaches
past the admin.
"""

from django.contrib import admin

from eixnpos.core.audit import AuditAdmin

from .models import SupplierAuditEntry


class SupplierAuditAdmin(AuditAdmin):
    """The tab is the filter the PRD's history view is built on, so the admin offers it too."""

    list_display = ("at", "subject", "actor", "source", "action", "field", "reason")
    list_filter = ("source", "action")
    search_fields = ("field", "reason", "subject__name")


admin.site.register(SupplierAuditEntry, SupplierAuditAdmin)
