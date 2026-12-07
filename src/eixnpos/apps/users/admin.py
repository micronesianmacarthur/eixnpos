"""Read-only admin for the account audit trail (docs/spec/README.md §7, core.md §5)."""

from django.contrib import admin

from eixnpos.core.audit import AuditAdmin

from .models import UserAuditEntry


class UserAuditAdmin(AuditAdmin):
    """The trail is readable so an operator can investigate; it is never writable."""

    list_display = ("at", "subject", "actor", "category", "action", "field", "reason")
    list_filter = ("category", "action")
    search_fields = ("field", "subject__username", "subject__display_name")


admin.site.register(UserAuditEntry, UserAuditAdmin)
