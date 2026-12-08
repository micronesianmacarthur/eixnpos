"""Read-only admin for the settings history (docs/spec/README.md §7, spec §1).

The trail is readable so an operator can see who changed what and why; it is never writable. The
other tables are edited through the App Settings screens, not the admin.
"""

from django.contrib import admin

from eixnpos.core.audit import AuditAdmin

from .models import AppSettingsAuditEntry


class AppSettingsAuditAdmin(AuditAdmin):
    """The tab is the filter the PRD's history view is built on, so the admin offers it too."""

    list_display = ("at", "tab", "action", "field", "actor", "reason")
    list_filter = ("tab", "action")
    search_fields = ("field", "reason")


admin.site.register(AppSettingsAuditEntry, AppSettingsAuditAdmin)
