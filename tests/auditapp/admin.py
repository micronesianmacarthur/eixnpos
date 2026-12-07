"""The test app registers its audit model read-only, the way every app must (core.md §5)."""

from django.contrib import admin

from eixnpos.core.audit import AuditAdmin
from tests.auditapp.models import WidgetAuditEntry

admin.site.register(WidgetAuditEntry, AuditAdmin)
