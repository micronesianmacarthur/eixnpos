"""Read-only admin for the customer audit trail (docs/spec/README.md §7, spec §1).

The trail is readable so a manager can investigate who changed a credit limit or archived an
account; it is never writable. Rows are written by the services only, and the model refuses an
update or delete even if someone reaches past the admin.
"""

from django.contrib import admin

from eixnpos.core.audit import AuditAdmin

from .models import CustomerAuditEntry

admin.site.register(CustomerAuditEntry, AuditAdmin)
